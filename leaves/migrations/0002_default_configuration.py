"""Built-in approval routes and leave categories (see leaves/defaults.py).

These are configuration defaults that the administrator can edit in the portal.
Policy values that could not be verified against an official LNMIIT document are
labelled as demo assumptions in ``policy_note``.
"""
from django.db import migrations

from leaves.defaults import ensure_defaults


def forwards(apps, schema_editor):
    ensure_defaults(apps)


def backwards(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [
        ("leaves", "0001_initial"),
        ("core", "0001_initial"),
    ]
    operations = [migrations.RunPython(forwards, backwards)]
