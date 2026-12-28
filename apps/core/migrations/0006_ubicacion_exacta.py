from django.db import migrations


def fix(apps, schema_editor):
    """La primera versión de 0005 cargaba una posición aproximada."""
    apps.get_model("core", "Company").objects.filter(pk=1, latitude=-32.948898).update(
        latitude=-32.9440636, longitude=-68.7846397, google_rating="4.9"
    )


class Migration(migrations.Migration):
    dependencies = [("core", "0005_ubicacion")]
    operations = [migrations.RunPython(fix, migrations.RunPython.noop)]
