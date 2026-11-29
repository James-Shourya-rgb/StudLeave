"""Effective-dated assignments (HOD, DOAA/Director, TA assignments).

An assignment counts only when it is marked active AND the date in question
falls inside its [start_date, end_date] period (end_date blank = open-ended).
"""
from django.db import models
from django.db.models import Q
from django.utils import timezone


def effective_on_q(on):
    return Q(is_active=True, start_date__lte=on) & (Q(end_date__isnull=True) | Q(end_date__gte=on))


def covering_q(start, end):
    """Active and valid on every day from start to end (inclusive)."""
    return Q(is_active=True, start_date__lte=start) & (Q(end_date__isnull=True) | Q(end_date__gte=end))


def overlap_q(start, end):
    """Active rows whose period shares at least one day with [start, end] (end None = open-ended)."""
    q = Q(is_active=True) & (Q(end_date__isnull=True) | Q(end_date__gte=start))
    if end is not None:
        q &= Q(start_date__lte=end)
    return q


class EffectiveQuerySet(models.QuerySet):
    def effective(self, on=None):
        return self.filter(effective_on_q(on or timezone.localdate()))

    def covering(self, start, end):
        return self.filter(covering_q(start, end))

    def overlapping(self, start, end):
        return self.filter(overlap_q(start, end))


def is_effective(obj, on=None):
    on = on or timezone.localdate()
    return bool(obj.is_active and obj.start_date <= on and (obj.end_date is None or obj.end_date >= on))


def covers(obj, start, end):
    return bool(obj.is_active and obj.start_date <= start and (obj.end_date is None or obj.end_date >= end))
