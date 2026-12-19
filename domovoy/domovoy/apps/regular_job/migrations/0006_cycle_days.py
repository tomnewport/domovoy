"""Each job's cycle (the usual gap between its scheduled dates), for ranking
overdue jobs by how many cycles late they are. Worked out here for existing
jobs; save() keeps it up to date from now on."""

from django.db import migrations, models

from domovoy.apps.regular_job.cycle import cycle_days
from domovoy.apps.regular_job.rules import Ruleset


def work_out_cycles(apps, schema_editor):
    Job = apps.get_model("regular_job", "RegularJobDefinition")
    jobs = list(Job.objects.all())
    for job in jobs:
        job.cycle_days = cycle_days(Ruleset.model_validate(job.rules or {}))
    Job.objects.bulk_update(jobs, ["cycle_days"], batch_size=200)


class Migration(migrations.Migration):

    dependencies = [
        ("regular_job", "0005_remove_regularjobinstance_bonus"),
    ]

    operations = [
        migrations.AddField(
            model_name="regularjobdefinition",
            name="cycle_days",
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.RunPython(work_out_cycles, migrations.RunPython.noop),
    ]
