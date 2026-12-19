"""Overdue bonuses are gone: by raising the helper's score, they meant whoever
was behind was given still more jobs. This takes the bonuses already awarded
back out of the totals:

- each completion's points lose their bonus (`value - bonus`), which corrects
  every chart, feed and total built from completions;
- each member's score in a home loses the bonuses they earned there, which
  corrects how future jobs are shared out.

Scores are then normalised as claim() keeps them, the lowest at 0, with the
shift carried into the home's base_score. A member's score plus base_score is
what they've earned since joining, so neither goes negative unless scores were
edited by hand (base_score is then floored at 0).

Bonuses recorded before 0002 are that migration's estimates, so this is exact
from 0002 on and as good as those estimates before. There's no way back: the
reverse leaves the points as they are.
"""

from django.db import migrations
from django.db.models import Sum


def remove_bonuses(apps, schema_editor):
    Instance = apps.get_model("regular_job", "RegularJobInstance")
    Membership = apps.get_model("dmv_home", "Membership")
    Home = apps.get_model("dmv_home", "Home")

    # Bonus points each member earned in each home.
    earned = {
        (row["job__home_id"], row["completed_by_id"]): row["total"]
        for row in Instance.objects.filter(bonus__gt=0)
        .order_by()
        .values("job__home_id", "completed_by_id")
        .annotate(total=Sum("bonus"))
    }

    changed = []
    for instance in Instance.objects.filter(bonus__gt=0):
        instance.value = max(0, instance.value - instance.bonus)
        instance.bonus = 0
        changed.append(instance)
    Instance.objects.bulk_update(changed, ["value", "bonus"], batch_size=500)

    for home in Home.objects.filter(id__in={home_id for home_id, _ in earned}):
        memberships = list(Membership.objects.filter(home=home))
        if not memberships:  # everyone who earned a bonus has since left
            continue
        scores = {m.id: m.score - earned.get((home.id, m.user_id), 0) for m in memberships}
        lowest = min(scores.values())
        for membership in memberships:
            membership.score = scores[membership.id] - lowest
        Membership.objects.bulk_update(memberships, ["score"])
        home.base_score = max(0, home.base_score + lowest)
        home.save(update_fields=["base_score"])


class Migration(migrations.Migration):

    dependencies = [
        ("regular_job", "0003_one_off_jobs"),
        ("dmv_home", "0002_initial"),
    ]

    operations = [
        migrations.RunPython(remove_bonuses, migrations.RunPython.noop),
    ]
