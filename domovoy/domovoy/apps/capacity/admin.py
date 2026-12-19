from django.contrib import admin

from domovoy.apps.capacity.models import (
    Commitment,
    Milestone,
    MilestoneDefinition,
    Occurrence,
    Part,
    Tag,
)


class PartInline(admin.StackedInline):
    model = Part
    extra = 0


@admin.register(Commitment)
class CommitmentAdmin(admin.ModelAdmin):
    list_display = ["name", "home", "status", "updated_at"]
    list_filter = ["status"]
    inlines = [PartInline]


class OccurrenceInline(admin.TabularInline):
    model = Occurrence
    extra = 0


@admin.register(Part)
class PartAdmin(admin.ModelAdmin):
    list_display = ["name", "commitment", "start_date"]
    inlines = [OccurrenceInline]


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ["name", "home"]


class MilestoneInline(admin.TabularInline):
    model = Milestone
    extra = 0
    raw_id_fields = ["occurrence", "reviewed_by"]


@admin.register(MilestoneDefinition)
class MilestoneDefinitionAdmin(admin.ModelAdmin):
    list_display = ["name", "commitment", "part", "anchor", "offset_days", "per_occurrence"]
    inlines = [MilestoneInline]
