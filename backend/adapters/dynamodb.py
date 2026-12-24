"""Native DynamoDB key-value storage for the existing twelve tables."""
from contextlib import contextmanager
from decimal import Decimal
from functools import lru_cache
from threading import RLock
from uuid import uuid4
import os
import sqlite3

import boto3
from boto3.dynamodb.types import TypeSerializer, TypeDeserializer
from botocore.exceptions import BotoCoreError, ClientError

from backend.adapters.repository import (
    TABLES, COLUMNS, NUMERIC_IDS, new_record, StorageUnavailable, StorageConflict, StorageLimit,
)

META = "__envirowatch_storage__"
SERIALIZER = TypeSerializer()
DESERIALIZER = TypeDeserializer()


def decimalize(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: decimalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [decimalize(item) for item in value]
    return value


def native(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {key: native(item) for key, item in value.items()}
    if isinstance(value, list):
        return [native(item) for item in value]
    return value


def encode(item):
    return {key: SERIALIZER.serialize(decimalize(value)) for key, value in item.items()}


def decode(item):
    return {key: native(DESERIALIZER.deserialize(value)) for key, value in item.items()}


class DynamoStore:
    def __init__(self, client, prefix="EnviroWatch_"):
        self.client = client
        self.prefix = prefix
        self.key_types = {}
        self.lock = RLock()

    def name(self, table):
        return self.prefix + TABLES[table][0]

    def validate(self):
        for table, (_, keys) in TABLES.items():
            description = self.client.describe_table(TableName=self.name(table))["Table"]
            if description.get("TableStatus") != "ACTIVE":
                raise StorageUnavailable(f"{self.name(table)} is not ACTIVE")
            schema = {key["KeyType"]: key["AttributeName"] for key in description["KeySchema"]}
            expected = dict(zip(("HASH", "RANGE"), (physical for _, physical in keys)))
            if schema != expected:
                raise StorageUnavailable(f"{self.name(table)}: expected key schema {expected}, got {schema}")
            types = {attribute["AttributeName"]: attribute["AttributeType"] for attribute in description["AttributeDefinitions"]}
            for logical, physical in keys:
                permitted = ("S", "N") if logical == "id" and table in NUMERIC_IDS else ("S",)
                if types[physical] not in permitted:
                    raise StorageUnavailable(f"{self.name(table)}.{physical}: expected {' or '.join(permitted)}")
            self.key_types[table] = types

    def key(self, table, row):
        result = {}
        for logical, physical in TABLES[table][1]:
            value = row[logical]
            if value is None or value == "":
                raise sqlite3.IntegrityError(f"Missing primary key {table}.{logical}")
            result[physical] = str(value) if self.key_types[table][physical] == "S" else int(value)
        return result

    def physical(self, table, row):
        item = dict(row, **self.key(table, row))
        for field in ("active", "simulated", "historical"):
            if field in item and item[field] is not None:
                item[field] = bool(item[field])
        return item

    def logical(self, table, item):
        row = {field: item.get(field) for field in COLUMNS[table]}
        for logical, physical in TABLES[table][1]:
            row[logical] = item[physical]
            if logical == "id" and table in NUMERIC_IDS:
                row[logical] = int(row[logical])
        for field in ("active", "simulated", "historical"):
            if field in row and row[field] is not None:
                row[field] = int(row[field])
        return row

    def read(self, table, filters):
        keys = TABLES[table][1]
        partition, physical = keys[0]
        if all(logical in filters for logical, _ in keys):
            result = self.client.get_item(TableName=self.name(table), Key=encode(self.key(table, filters)), ConsistentRead=True)
            return [self.logical(table, decode(result["Item"]))] if "Item" in result else []
        args = {"TableName": self.name(table), "ConsistentRead": True}
        method = self.client.scan
        if partition in filters:
            method = self.client.query
            args.update(KeyConditionExpression="#pk = :pk", ExpressionAttributeNames={"#pk": physical},
                        ExpressionAttributeValues=encode({":pk": filters[partition]}))
        output = []
        while True:
            result = method(**args)
            for raw in result.get("Items", []):
                item = decode(raw)
                if table == "application_settings" and item.get("setting_key") == META:
                    continue
                output.append(self.logical(table, item))
            if not result.get("LastEvaluatedKey"):
                break
            args["ExclusiveStartKey"] = result["LastEvaluatedKey"]
        return output

    def metadata(self):
        result = self.client.get_item(TableName=self.name("application_settings"),
                                      Key=encode({"setting_key": META}), ConsistentRead=True)
        if "Item" in result:
            return decode(result["Item"]), True
        counters = {table: max((row["id"] for row in self.read(table, {})), default=0) for table in NUMERIC_IDS}
        return {"setting_key": META, "revision": 0, "counters": counters}, False

    @contextmanager
    def transaction(self, *, write=False):
        # One process serializes access. The conditional revision also protects against
        # writes from another application process or the migration command.
        with self.lock:
            try:
                work = DynamoUnit(self, write)
                yield work
                work.commit()
            except ClientError as exc:
                error = exc.response.get("Error", {}).get("Code", "")
                if error in ("TransactionCanceledException", "TransactionConflictException", "ConditionalCheckFailedException"):
                    raise StorageConflict("Concurrent DynamoDB operation; retry the request.") from exc
                raise StorageUnavailable("DynamoDB operation failed. Check Region, IAM and table configuration.") from exc
            except BotoCoreError as exc:
                raise StorageUnavailable("DynamoDB connection failed.") from exc


class DynamoUnit:
    def __init__(self, store, write):
        self.store = store
        self.write = write
        self.pending = {}
        self.new_items = set()
        self.cache = {}
        self.meta, self.meta_exists = store.metadata() if write else (None, False)

    def identity(self, table, row):
        return table, tuple(self.store.key(table, row).items())

    def list(self, table, **filters):
        fields = TABLES[table][1]
        # Cache only exact primary keys or the queried partition; filters on
        # other attributes are applied to the complete paginated result.
        key_filters = {logical: filters[logical] for logical, _ in fields if logical in filters}
        if fields[0][0] not in key_filters:
            key_filters = {}
        elif len(key_filters) != len(fields):
            key_filters = {fields[0][0]: key_filters[fields[0][0]]}
        key = table, tuple(key_filters.items())
        if key not in self.cache:
            self.cache[key] = self.store.read(table, key_filters)
        rows = {self.identity(table, row): row for row in self.cache[key]}
        rows.update({identity: row for identity, row in self.pending.items()
                     if identity[0] == table and all(row.get(k) == v for k, v in key_filters.items())})
        return [dict(row) for row in rows.values() if all(row.get(k) == v for k, v in filters.items())]

    def get(self, table, **filters):
        return next(iter(self.list(table, **filters)), None)

    def stage(self, table, record):
        if not self.write:
            raise RuntimeError("Use a write transaction for data changes")
        self.pending[self.identity(table, record)] = dict(record)
        return record

    def insert(self, table, **values):
        record = new_record(table, values)
        if table == "environmental_readings" and not self.get("sensors", id=record["station_id"]):
            raise sqlite3.IntegrityError("Unknown station")
        if table in NUMERIC_IDS:
            counter = self.meta["counters"].get(table, 0)
            if record["id"] is None:
                record["id"] = counter + 1
            self.meta["counters"][table] = max(counter, record["id"])
        keys = {field: record[field] for field, _ in TABLES[table][1]}
        if self.get(table, **keys):
            raise sqlite3.IntegrityError(f"UNIQUE constraint failed: {table}")
        self.new_items.add(self.identity(table, record))
        return self.stage(table, record)

    def update(self, table, where, **values):
        rows = self.list(table, **where)
        if table == "episode_events":
            raise sqlite3.IntegrityError("Immutable episode history")
        for row in rows:
            self.stage(table, dict(row, **values))
        return len(rows)

    def upsert(self, table, **values):
        keys = {field: values[field] for field, _ in TABLES[table][1]}
        existing = self.get(table, **keys)
        return self.stage(table, dict(existing, **values)) if existing else self.insert(table, **values)

    def commit(self):
        if not self.pending:
            return
        if len(self.pending) > 99:
            raise StorageLimit("DynamoDB supports at most 99 changed records in this atomic request. Split large CSV imports.")
        revision = self.meta["revision"]
        meta = dict(self.meta, revision=revision + 1)
        condition = ("#revision = :revision" if self.meta_exists else "attribute_not_exists(#key)")
        metadata_put = {"TableName": self.store.name("application_settings"), "Item": encode(meta),
                        "ConditionExpression": condition,
                        "ExpressionAttributeNames": {"#revision": "revision"} if self.meta_exists else {"#key": "setting_key"}}
        if self.meta_exists:
            metadata_put["ExpressionAttributeValues"] = encode({":revision": revision})
        actions = [{"Put": metadata_put}]
        for identity, row in self.pending.items():
            table = identity[0]
            put = {"TableName": self.store.name(table), "Item": encode(self.store.physical(table, row))}
            if identity in self.new_items:
                put.update(ConditionExpression="attribute_not_exists(#pk)",
                           ExpressionAttributeNames={"#pk": TABLES[table][1][0][1]})
            actions.append({"Put": put})
        self.store.client.transact_write_items(TransactItems=actions, ClientRequestToken=uuid4().hex)


@lru_cache(maxsize=1)
def cloud_store():
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    client = boto3.client("dynamodb", region_name=region, endpoint_url=os.getenv("DYNAMODB_ENDPOINT_URL"))
    store = DynamoStore(client, os.getenv("DYNAMODB_TABLE_PREFIX", "EnviroWatch_"))
    try:
        store.validate()
    except (ClientError, BotoCoreError) as exc:
        raise StorageUnavailable(f"Unable to verify DynamoDB tables: {exc}") from exc
    return store
