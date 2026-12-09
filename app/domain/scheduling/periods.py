"""Domaine pur pour la gestion des fréquences et des périodes temporelles de contrôle."""  # [fin de ligne masquée dans la vidéo]

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from enum import Enum


class Frequency(str, Enum):
    weekly = "weekly"
    monthly = "monthly"
    quarterly = "quarterly"
    semiannual = "semiannual"
    annual = "annual"
    ad_hoc = "ad_hoc"


def add_business_days(d: date, n: int, holidays: set[date] | None = None) -> date:
    """Ajoute n jours ouvrés (lundi au vendredi hors jours fériés). Si n == 0, renvoie d."""
    h_set = holidays or set()
    current = d
    step = 1 if n >= 0 else -1
    remaining = abs(n)
    while remaining > 0:
        current += timedelta(days=step)
        if current.weekday() < 5 and current not in h_set:
            remaining -= 1
    return current


@dataclass(frozen=True, order=True)
class Period:
    frequency: Frequency
    key: str  # '2026-W41' | '2026-09' | '2026-Q3' | '2026-S2' | '2026' | 'ADHOC-<id>'
    start: date
    end: date  # inclus

    def contains(self, d: date) -> bool:
        return self.start <= d <= self.end

    def label(self, lang: str = "fr") -> str:
        fr_months = [
            "",
            "Janvier",
            "Février",
            "Mars",
            "Avril",
            "Mai",
            "Juin",
            "Juillet",
            "Août",
            "Septembre",
            "Octobre",
            "Novembre",
            "Décembre",
        ]
        en_months = [
            "",
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ]

        if self.frequency == Frequency.weekly:
            m = re.match(r"^(\d{4})-W(\d{2})$", self.key)
            if m:
                year, w = m.groups()
                return f"S{int(w)} {year}" if lang == "fr" else f"W{int(w)} {year}"
            return self.key

        if self.frequency == Frequency.monthly:
            m = re.match(r"^(\d{4})-(\d{2})$", self.key)
            if m:
                year, mon = m.groups()
                idx = int(mon)
                month_name = fr_months[idx] if lang == "fr" else en_months[idx]
                return f"{month_name} {year}"
            return self.key

        if self.frequency == Frequency.quarterly:
            m = re.match(r"^(\d{4})-Q(\d)$", self.key)
            if m:
                year, q = m.groups()
                return f"T{q} {year}" if lang == "fr" else f"Q{q} {year}"
            return self.key

        if self.frequency == Frequency.semiannual:
            m = re.match(r"^(\d{4})-S(\d)$", self.key)
            if m:
                year, s = m.groups()
                return f"S{s} {year}" if lang == "fr" else f"H{s} {year}"
            return self.key

        if self.frequency == Frequency.annual:
            return self.key

        if self.frequency == Frequency.ad_hoc:
            return f"Ad hoc ({self.key})"

        return self.key

    @staticmethod
    def for_date(
        d: date,
        freq: Frequency,
        interval: int = 1,
        fiscal_start_month: int = 1,
    ) -> "Period":
        if freq == Frequency.ad_hoc:
            return Period(
                frequency=Frequency.ad_hoc,
                key=f"ADHOC-{d.isoformat()}",
                start=d,
                end=d,
            )

        if freq == Frequency.weekly:
            iso_year, iso_week, _ = d.isocalendar()
            monday = d - timedelta(days=d.weekday())
            sunday = monday + timedelta(days=6)
            key = f"{iso_year:04d}-W{iso_week:02d}"
            return Period(frequency=Frequency.weekly, key=key, start=monday, end=sunday)

        if freq == Frequency.monthly:
            # interval mensuel (ex: bimestriel si interval=2)
            # aligné sur fiscal_start_month
            month_offset = (d.month - fiscal_start_month) % 12
            block_idx = (month_offset // interval) * interval
            # Trouver le mois de début réel
            start_month_val = (fiscal_start_month - 1 + block_idx) % 12 + 1
            # Déduire l'année de début
            # Si le mois actuel d.month >= fiscal_start_month, l'année d'exercice commence en d.year
            # Sinon, en d.year - 1
            fiscal_year = d.year if d.month >= fiscal_start_month else d.year - 1
            if fiscal_start_month == 1:
                start_year = d.year
            else:
                start_year = fiscal_year if start_month_val >= fiscal_start_month else fiscal_year + 1

            start_date = date(start_year, start_month_val, 1)

            # Fin du bloc d'intervalle
            end_month_val = (start_month_val - 1 + interval - 1) % 12 + 1
            end_year = start_year + ((start_month_val - 1 + interval - 1) // 12)
            last_day = calendar.monthrange(end_year, end_month_val)[1]
            end_date = date(end_year, end_month_val, last_day)

            if interval == 1:
                key = f"{d.year:04d}-{d.month:02d}"
            else:
                key = f"{start_year:04d}-{start_month_val:02d}-I{interval}"
            return Period(frequency=Frequency.monthly, key=key, start=start_date, end=end_date)

        if freq == Frequency.quarterly:
            # 4 trimestres de 3 mois alignés sur fiscal_start_month
            month_offset = (d.month - fiscal_start_month) % 12
            q_idx = (month_offset // 3) + 1
            fiscal_year = d.year if d.month >= fiscal_start_month else d.year - 1

            start_month = (fiscal_start_month - 1 + (q_idx - 1) * 3) % 12 + 1
            start_year = fiscal_year if start_month >= fiscal_start_month or fiscal_start_month == 1 else fiscal_year + 1
            start_date = date(start_year, start_month, 1)

            end_month = (start_month + 2 - 1) % 12 + 1
            end_year = start_year + ((start_month + 2 - 1) // 12)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)

            key = f"{fiscal_year:04d}-Q{q_idx}"
            return Period(frequency=Frequency.quarterly, key=key, start=start_date, end=end_date)

        if freq == Frequency.semiannual:
            month_offset = (d.month - fiscal_start_month) % 12
            s_idx = (month_offset // 6) + 1
            fiscal_year = d.year if d.month >= fiscal_start_month else d.year - 1

            start_month = (fiscal_start_month - 1 + (s_idx - 1) * 6) % 12 + 1
            start_year = fiscal_year if start_month >= fiscal_start_month or fiscal_start_month == 1 else fiscal_year + 1
            start_date = date(start_year, start_month, 1)

            end_month = (start_month + 5 - 1) % 12 + 1
            end_year = start_year + ((start_month + 5 - 1) // 12)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)

            key = f"{fiscal_year:04d}-S{s_idx}"
            return Period(frequency=Frequency.semiannual, key=key, start=start_date, end=end_date)

        if freq == Frequency.annual:
            fiscal_year = d.year if d.month >= fiscal_start_month else d.year - 1
            start_date = date(fiscal_year, fiscal_start_month, 1)
            end_month = (fiscal_start_month + 10) % 12 + 1
            end_year = fiscal_year if fiscal_start_month == 1 else fiscal_year + 1
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)

            key = f"{fiscal_year:04d}"
            return Period(frequency=Frequency.annual, key=key, start=start_date, end=end_date)

        raise ValueError(f"Fréquence non supportée : {freq}")

    @staticmethod
    def parse(key: str, fiscal_start_month: int = 1) -> "Period":
        # ADHOC
        if key.startswith("ADHOC-"):
            tail = key[len("ADHOC-") :]
            m = re.match(r"^(\d{4}-\d{2}-\d{2})", tail)
            if m:
                d = date.fromisoformat(m.group(1))
                return Period(Frequency.ad_hoc, key, d, d)
            today = date.today()
            return Period(Frequency.ad_hoc, key, today, today)

        # Weekly: YYYY-Www
        m = re.match(r"^(\d{4})-W(\d{2})$", key)
        if m:
            iso_year, iso_week = int(m.group(1)), int(m.group(2))
            # 4 janvier est toujours dans la semaine 1 selon ISO 8601
            d_week1 = date(iso_year, 1, 4)
            monday_w1 = d_week1 - timedelta(days=d_week1.weekday())
            target_monday = monday_w1 + timedelta(weeks=iso_week - 1)
            target_sunday = target_monday + timedelta(days=6)
            return Period(Frequency.weekly, key, target_monday, target_sunday)

        # Quarterly: YYYY-Qn
        m = re.match(r"^(\d{4})-Q([1-4])$", key)
        if m:
            fiscal_year, q_idx = int(m.group(1)), int(m.group(2))
            start_month = (fiscal_start_month - 1 + (q_idx - 1) * 3) % 12 + 1
            start_year = fiscal_year if start_month >= fiscal_start_month or fiscal_start_month == 1 else fiscal_year + 1
            start_date = date(start_year, start_month, 1)

            end_month = (start_month + 2 - 1) % 12 + 1
            end_year = start_year + ((start_month + 2 - 1) // 12)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)
            return Period(Frequency.quarterly, key, start_date, end_date)

        # Semiannual: YYYY-Sn
        m = re.match(r"^(\d{4})-S([1-2])$", key)
        if m:
            fiscal_year, s_idx = int(m.group(1)), int(m.group(2))
            start_month = (fiscal_start_month - 1 + (s_idx - 1) * 6) % 12 + 1
            start_year = fiscal_year if start_month >= fiscal_start_month or fiscal_start_month == 1 else fiscal_year + 1
            start_date = date(start_year, start_month, 1)

            end_month = (start_month + 5 - 1) % 12 + 1
            end_year = start_year + ((start_month + 5 - 1) // 12)
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)
            return Period(Frequency.semiannual, key, start_date, end_date)

        # Monthly: YYYY-MM
        m = re.match(r"^(\d{4})-(\d{2})$", key)
        if m:
            year, month = int(m.group(1)), int(m.group(2))
            start_date = date(year, month, 1)
            last_day = calendar.monthrange(year, month)[1]
            end_date = date(year, month, last_day)
            return Period(Frequency.monthly, key, start_date, end_date)

        # Annual: YYYY
        m = re.match(r"^(\d{4})$", key)
        if m:
            fiscal_year = int(m.group(1))
            start_date = date(fiscal_year, fiscal_start_month, 1)
            end_month = (fiscal_start_month + 10) % 12 + 1
            end_year = fiscal_year if fiscal_start_month == 1 else fiscal_year + 1
            last_day = calendar.monthrange(end_year, end_month)[1]
            end_date = date(end_year, end_month, last_day)
            return Period(Frequency.annual, key, start_date, end_date)

        raise ValueError(f"Impossible de parser la clé de période : {key}")

    def next(self, interval: int = 1) -> "Period":
        if self.frequency == Frequency.weekly:
            next_start = self.start + timedelta(weeks=interval)
            return Period.for_date(next_start, Frequency.weekly)
        elif self.frequency == Frequency.monthly:
            # Avancer d'un jour après la fin
            next_date = self.end + timedelta(days=1)
            return Period.for_date(next_date, Frequency.monthly, interval=interval)
        elif self.frequency == Frequency.quarterly:
            next_date = self.end + timedelta(days=1)
            return Period.for_date(next_date, Frequency.quarterly)
        elif self.frequency == Frequency.semiannual:
            next_date = self.end + timedelta(days=1)
            return Period.for_date(next_date, Frequency.semiannual)
        elif self.frequency == Frequency.annual:
            next_date = self.end + timedelta(days=1)
            return Period.for_date(next_date, Frequency.annual)
        return self

    def previous(self, interval: int = 1) -> "Period":
        if self.frequency == Frequency.weekly:
            prev_start = self.start - timedelta(weeks=interval)
            return Period.for_date(prev_start, Frequency.weekly)
        elif self.frequency == Frequency.monthly:
            prev_date = self.start - timedelta(days=1)
            return Period.for_date(prev_date, Frequency.monthly, interval=interval)
        elif self.frequency == Frequency.quarterly:
            prev_date = self.start - timedelta(days=1)
            return Period.for_date(prev_date, Frequency.quarterly)
        elif self.frequency == Frequency.semiannual:
            prev_date = self.start - timedelta(days=1)
            return Period.for_date(prev_date, Frequency.semiannual)
        elif self.frequency == Frequency.annual:
            prev_date = self.start - timedelta(days=1)
            return Period.for_date(prev_date, Frequency.annual)
        return self


def due_date(
    period: Period,
    offset_days: int = 10,
    business_days: bool = True,
    holidays: set[date] | None = None,
) -> date:
    """Échéance = fin de période + offset (jours ouvrés ou calendaires)."""
    if business_days:
        return add_business_days(period.end, offset_days, holidays)
    return period.end + timedelta(days=offset_days)
