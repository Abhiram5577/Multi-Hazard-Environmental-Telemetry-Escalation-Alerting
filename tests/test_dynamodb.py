"""Cloud-backend regression tests. Moto intercepts the SDK; no real AWS writes."""
import importlib.util
import io
import re
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

from backend.adapters.repository import TABLES, NUMERIC_IDS, StorageConflict, StorageUnavailable

HAS_MOTO = importlib.util.find_spec("moto") is not None


@unittest.skipUnless(HAS_MOTO, "Install optional moto[dynamodb] for offline cloud regression")
class DynamoDBTests(unittest.TestCase):
    def setUp(self):
        import boto3
        from moto import mock_aws
        from backend.adapters.dynamodb import DynamoStore
        self.mock = mock_aws()
        self.mock.start()
        self.addCleanup(self.mock.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.client = boto3.client("dynamodb", region_name="ap-south-1")
        self.store = DynamoStore(self.client)
        for logical, (_, keys) in TABLES.items():
            self.client.create_table(
                TableName=self.store.name(logical),
                KeySchema=[{"AttributeName": physical, "KeyType": kind}
                           for kind, (_, physical) in zip(("HASH", "RANGE"), keys)],
                AttributeDefinitions=[{"AttributeName": physical,
                                       "AttributeType": "N" if field == "id" and logical in NUMERIC_IDS else "S"}
                                      for field, physical in keys],
                BillingMode="PAY_PER_REQUEST",
            )
        self.store.validate()
        for target, value in (
            ("backend.adapters.repository.DATABASE_BACKEND", "dynamodb"),
            ("backend.adapters.dynamodb.cloud_store", lambda: self.store),
            ("backend.database.DB_PATH", self.folder / "test.db"),
            ("backend.adapters.storage.DATASET_DIR", self.folder),
            ("backend.adapters.storage.REPORTS_DIR", self.folder),
        ):
            context = patch(target, value)
            context.start()
            self.addCleanup(context.stop)
        from backend.app import app, seed
        # module may have been loaded by the SQLite regression suite
        seed()
        self.app = app
        self.browser = app.test_client()
        self.addCleanup(self.browser.close) if hasattr(self.browser, "close") else None

    def login(self):
        from secrets import token_urlsafe
        password = token_urlsafe(24)

        def form(path, **data):
            page = self.browser.get(path)
            token = re.search(r'name="auth_token" value="([^"]+)"', page.get_data(as_text=True)).group(1)
            page.close()
            return self.browser.post(path, data=dict(data, auth_token=token))

        self.assertEqual(form("/create-account", username="cloud-test", password=password, confirm=password).status_code, 303)
        self.assertEqual(form("/login", username="cloud-test", password=password).status_code, 303)

    def scenario(self, name):
        response = self.browser.post("/api/simulator/run", json={"scenario": name})
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.json

    def test_full_cloud_workflow(self):
        from backend.services.health import sweep
        self.assertEqual(self.browser.get("/api/dashboard").status_code, 401)
        self.login()
        initial = self.browser.get("/api/dashboard").json
        self.assertEqual(initial["risk_distribution"], {"Unavailable":6})
        self.assertEqual(initial["readings"], [])
        sweep()
        self.assertEqual(len(self.store.read("health_events", {})), 6)
        self.scenario("false_alarm")
        self.assertEqual(self.browser.get("/api/alerts").json, [])
        self.scenario("sustained")
        self.scenario("sustained")
        incidents = self.browser.get("/api/incidents").json
        self.assertEqual(len(incidents), 1)
        self.assertEqual(len(self.browser.get("/api/alerts").json), 1)
        incident = incidents[0]["id"]
        for key, status in (("missing_heartbeat", "Missing"), ("stale_data", "Stale"), ("invalid_reading", "Invalid")):
            result = self.scenario(key)
            self.assertEqual((result["sensor_status"], result["risk_level"]), (status, "Unavailable"))
        self.scenario("recovery")
        self.assertEqual(self.browser.get("/api/incidents").json[0]["environment_status"], "Recovered")
        events = self.browser.get("/api/incidents/"+incident+"/events").json
        self.assertTrue(any(event["event"] == "Recovered" for event in events))
        self.assertEqual(self.browser.post("/api/settings", json={"persistence_count":3}).status_code, 200)
        self.assertEqual(self.browser.get("/api/settings").json["persistence_count"], 3)
        reading = {"station_id":"IN-DEL-01", "observed_at":datetime.now(timezone.utc).isoformat(),
                   "rainfall_mm":12.5, "simulated":True}
        self.assertEqual(self.browser.post("/api/readings", json=reading).status_code, 201)
        self.assertEqual(self.browser.post("/api/readings", json=reading).status_code, 409)
        items = self.client.query(TableName=self.store.name("environmental_readings"),
                                  KeyConditionExpression="station_id = :station",
                                  ExpressionAttributeValues={":station":{"S":"IN-DEL-01"}})["Items"]
        self.assertEqual(items[0]["rainfall_mm"], {"N":"12.5"})
        self.assertEqual(items[0]["simulated"], {"BOOL":True})
        # All history and accounts are still accessible using a fresh datastore instance.
        from backend.adapters.dynamodb import DynamoStore
        self.store = DynamoStore(self.client)
        self.store.validate()
        self.assertEqual(len(self.browser.get("/api/incidents").json),1)
        self.assertEqual(len(self.store.read("users",{})),1)

    def test_migration_and_conflict(self):
        from backend.database import init_db
        from backend.app import seed
        from backend.auth import create_user
        from backend.migrate_dynamodb import backup_source, source_rows, migrate
        from backend.adapters.repository import transaction
        source = self.folder / "test.db"
        init_db()
        with patch("backend.adapters.repository.DATABASE_BACKEND", "sqlite"):
            seed()
            create_user("fixture-account", "fixture-password-only-for-test")
            with transaction(write=True) as db:
                reading = db.insert("environmental_readings", station_id="IN-DEL-01", observed_at="2020-01-01T00:00:00+00:00",
                                    rainfall_mm=12.5, source="QA archive", historical=1, frequency="daily")
                db.insert("risk_assessments", station_id="IN-DEL-01", reading_id=reading["id"], assessed_at=reading["observed_at"],
                          risk_level="Normal", score=0, explanation="Fixture")
        # Cloud seeding already initialized stations/settings, so use a separate
        # table prefix to test migration into genuinely empty target tables.
        from backend.adapters.dynamodb import DynamoStore
        target = DynamoStore(self.client, "Migration_")
        for table, (_, keys) in TABLES.items():
            self.client.create_table(
                TableName=target.name(table),
                KeySchema=[{"AttributeName": p, "KeyType": k} for k, (_,p) in zip(("HASH","RANGE"),keys)],
                AttributeDefinitions=[{"AttributeName": p, "AttributeType":"S"} for _,p in keys],
                BillingMode="PAY_PER_REQUEST")
        snapshot = backup_source(source)
        original = source_rows(snapshot)
        plan = migrate(target, original)
        self.assertEqual(plan["environmental_readings"]["new"], 1)
        self.assertEqual(target.read("environmental_readings", {}), [])
        migrate(target, original, apply=True)
        self.assertEqual(migrate(target, original)["users"]["new"], 0)
        self.assertEqual(source_rows(source), original)
        self.assertEqual(target.read("environmental_readings", {}), original["environmental_readings"])
        self.assertEqual(target.read("risk_assessments", {}), original["risk_assessments"])
        with target.transaction(write=True) as db:
            db.update("environmental_readings", {"station_id":"IN-DEL-01"}, rainfall_mm=99)
        with self.assertRaises(StorageConflict):
            migrate(target, original, apply=True)
        self.assertEqual(target.read("environmental_readings", {})[0]["rainfall_mm"], 99)

    def test_pagination_historical_upload_and_report(self):
        self.login()
        raw = ("station_id,observed_at,rainfall_mm,source,frequency\n" +
               "\n".join(f"IN-DEL-01,2020-01-0{day}T00:00:00+00:00,{day},QA archive,daily" for day in range(1,6))).encode()
        response = self.browser.post("/api/historical/upload", data={"file":(io.BytesIO(raw),"fixture.csv")})
        self.assertEqual(response.status_code, 200, response.json)
        original_query = self.client.query
        with patch.object(self.client, "query", side_effect=lambda **kwargs: original_query(**kwargs, Limit=2)) as query:
            data = self.browser.get("/api/historical?station_id=IN-DEL-01&frequency=daily&page_size=2&page=2").json
            self.assertEqual(data["total"], 5)
            self.assertEqual(len(data["rows"]), 2)
            self.assertGreaterEqual(query.call_count,3)
        self.assertEqual(self.browser.get("/api/dashboard").json["readings"], [])
        self.assertEqual(self.browser.get("/api/alerts").json, [])
        report = self.browser.get("/api/reports/historical.csv?station_id=IN-DEL-01&frequency=daily")
        try:
            self.assertEqual(report.status_code, 200)
            self.assertEqual(report.data.count(b"QA archive"), 5)
        finally:
            report.close()

    def test_concurrent_revision_prevents_overwrites(self):
        from backend.adapters.dynamodb import DynamoStore
        other = DynamoStore(self.client)
        other.validate()
        with self.assertRaises(StorageConflict):
            with self.store.transaction(write=True) as first:
                first.insert("users", username="first", password_hash="test-fixture-hash")
                with other.transaction(write=True) as second:
                    second.insert("users", username="second", password_hash="test-fixture-hash")
        self.assertEqual([user["username"] for user in self.store.read("users",{})], ["second"])

    def test_incompatible_key_schema_rejected(self):
        from backend.adapters.dynamodb import DynamoStore
        wrong = DynamoStore(self.client, prefix="Wrong_")
        self.client.create_table(TableName=wrong.name("sensors"), KeySchema=[{"AttributeName":"id","KeyType":"HASH"}],
                                 AttributeDefinitions=[{"AttributeName":"id","AttributeType":"S"}], BillingMode="PAY_PER_REQUEST")
        with self.assertRaises(StorageUnavailable):
            wrong.validate()
