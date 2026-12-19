from naseco_fieldopsbackend.field_stock import run_report


def execute(filters=None):
    return run_report(filters, returns_only=False)
