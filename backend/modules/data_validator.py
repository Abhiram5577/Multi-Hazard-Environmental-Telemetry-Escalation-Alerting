from .sensor_monitor import validate_reading

def validate_csv_row(row):
    return validate_reading(row)
