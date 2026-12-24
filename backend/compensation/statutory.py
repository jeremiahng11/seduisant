"""Malaysian statutory payroll contributions: EPF (KWSP), SOCSO (PERKESO Act 4) incl. LINDUNG 24 Jam / SKBBK,
EIS (Act 800) and the HRD Corp levy. PCB (monthly tax deduction) is entered per employee from LHDN's calculator.

Sources (checked December 2026):
* EPF Third Schedule (from October 2025 wages): employee 11%, employer 13% for wages up to RM5,000 and 12% above;
  citizens 60+: employer 4%, employee 0%; non-citizen PR 60+: 6.5%/5.5% (6%/5.5% above RM5,000); foreign workers
  (mandatory from October 2025): 2%/2% of actual wages. Wages up to RM20,000 are read in bands (RM20 to RM5,000,
  RM100 to RM20,000) at the band's upper limit; contributions with cents are rounded up to the next ringgit.
  Above RM20,000: straight percentage (11% / 12%).
* SOCSO + SKBBK: PERKESO "New contribution rate including SKBBK" table (from 1 June 2026), wage ceiling RM6,000.
  First Category (under 60; foreign workers under 60 too): employer + employee invalidity share; Second Category
  (60+, or first insured at 55+): employer only. SKBBK (LINDUNG 24 Jam) is an employee-only share for both.
* EIS: 0.2% + 0.2% on the band's assumed wage, ceiling RM6,000; not for foreign workers, nor from age 60
  (nor 57+ who never contributed before 57: mark them EIS-exempt).
* HRD Corp levy: 1% (10+ Malaysian employees) of basic salary + fixed allowance − unpaid leave; Malaysians only.
"""
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

D = Decimal
ZERO = D("0")

# PERKESO Act 4 table incl. SKBBK, effective 1 June 2026:
# (band upper limit, 1st cat employer, 1st cat employee (invalidity), SKBBK employee, 2nd cat employer)
SOCSO_TABLE = [
    (30, "0.40", "0.10", "0.20", "0.30"), (50, "0.70", "0.20", "0.30", "0.50"), (70, "1.10", "0.30", "0.50", "0.80"),
    (100, "1.50", "0.40", "0.65", "1.10"), (140, "2.10", "0.60", "0.90", "1.50"), (200, "2.95", "0.85", "1.25", "2.10"),
    (300, "4.35", "1.25", "1.85", "3.10"), (400, "6.15", "1.75", "2.65", "4.40"), (500, "7.85", "2.25", "3.35", "5.60"),
    (600, "9.65", "2.75", "4.15", "6.90"), (700, "11.35", "3.25", "4.85", "8.10"), (800, "13.15", "3.75", "5.65", "9.40"),
    (900, "14.85", "4.25", "6.35", "10.60"), (1000, "16.65", "4.75", "7.15", "11.90"),
    (1100, "18.35", "5.25", "7.85", "13.10"), (1200, "20.15", "5.75", "8.65", "14.40"),
    (1300, "21.85", "6.25", "9.35", "15.60"), (1400, "23.65", "6.75", "10.15", "16.90"),
    (1500, "25.35", "7.25", "10.85", "18.10"), (1600, "27.15", "7.75", "11.65", "19.40"),
    (1700, "28.85", "8.25", "12.35", "20.60"), (1800, "30.65", "8.75", "13.15", "21.90"),
    (1900, "32.35", "9.25", "13.85", "23.10"), (2000, "34.15", "9.75", "14.65", "24.40"),
    (2100, "35.85", "10.25", "15.35", "25.60"), (2200, "37.65", "10.75", "16.15", "26.90"),
    (2300, "39.35", "11.25", "16.85", "28.10"), (2400, "41.15", "11.75", "17.65", "29.40"),
    (2500, "42.85", "12.25", "18.35", "30.60"), (2600, "44.65", "12.75", "19.15", "31.90"),
    (2700, "46.35", "13.25", "19.85", "33.10"), (2800, "48.15", "13.75", "20.65", "34.40"),
    (2900, "49.85", "14.25", "21.35", "35.60"), (3000, "51.65", "14.75", "22.15", "36.90"),
    (3100, "53.35", "15.25", "22.85", "38.10"), (3200, "55.15", "15.75", "23.65", "39.40"),
    (3300, "56.85", "16.25", "24.35", "40.60"), (3400, "58.65", "16.75", "25.15", "41.90"),
    (3500, "60.35", "17.25", "25.85", "43.10"), (3600, "62.15", "17.75", "26.65", "44.40"),
    (3700, "63.85", "18.25", "27.35", "45.60"), (3800, "65.65", "18.75", "28.15", "46.90"),
    (3900, "67.35", "19.25", "28.85", "48.10"), (4000, "69.15", "19.75", "29.65", "49.40"),
    (4100, "70.85", "20.25", "30.35", "50.60"), (4200, "72.65", "20.75", "31.15", "51.90"),
    (4300, "74.35", "21.25", "31.85", "53.10"), (4400, "76.15", "21.75", "32.65", "54.40"),
    (4500, "77.85", "22.25", "33.35", "55.60"), (4600, "79.65", "22.75", "34.15", "56.90"),
    (4700, "81.35", "23.25", "34.85", "58.10"), (4800, "83.15", "23.75", "35.65", "59.40"),
    (4900, "84.85", "24.25", "36.35", "60.60"), (5000, "86.65", "24.75", "37.15", "61.90"),
    (5100, "88.35", "25.25", "37.85", "63.10"), (5200, "90.15", "25.75", "38.65", "64.40"),
    (5300, "91.85", "26.25", "39.35", "65.60"), (5400, "93.65", "26.75", "40.15", "66.90"),
    (5500, "95.35", "27.25", "40.85", "68.10"), (5600, "97.15", "27.75", "41.65", "69.40"),
    (5700, "98.85", "28.25", "42.35", "70.60"), (5800, "100.65", "28.75", "43.15", "71.90"),
    (5900, "102.35", "29.25", "43.85", "73.10"), (6000, "104.15", "29.75", "44.65", "74.40"),
]
CEILING = D("6000")


def _ceil_ringgit(x):
    return D(x).quantize(D("1"), rounding=ROUND_CEILING)


def _band(wage):
    """The PERKESO band (lower, upper, row) for a wage; wages above the ceiling use the last row."""
    lower = D("0")
    for row in SOCSO_TABLE:
        if wage <= row[0]:
            return lower, D(row[0]), row
        lower = D(row[0])
    return D("5900"), CEILING, SOCSO_TABLE[-1]


def age_on(dob, day):
    if not dob:
        return None
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))


def epf(wages, residency="MY", age=None, wages_excl_bonus=None):
    """(employee, employer) EPF in whole ringgit."""
    w = D(wages)
    if w <= 10:
        return ZERO, ZERO
    base_for_rate = D(wages_excl_bonus if wages_excl_bonus is not None else wages)
    if residency == "FOREIGN":       # 2% + 2% of actual wages, cents rounded up
        return _ceil_ringgit(w * D("0.02")), _ceil_ringgit(w * D("0.02"))
    sixty = age is not None and age >= 60
    if residency == "PR" and sixty:
        ee, er = D("0.055"), (D("0.065") if base_for_rate <= 5000 else D("0.06"))
    elif sixty:
        ee, er = ZERO, D("0.04")
    else:
        ee, er = D("0.11"), (D("0.13") if base_for_rate <= 5000 else D("0.12"))
    if w > 20000:
        return _ceil_ringgit(w * ee), _ceil_ringgit(w * (D("0.12") if not sixty else er))
    step = D("20") if w <= 5000 else D("100")
    upper = (w / step).to_integral_value(rounding=ROUND_CEILING) * step
    return _ceil_ringgit(upper * ee), _ceil_ringgit(upper * er)


def socso(wages, category=1, skbbk=True):
    """(employee invalidity, SKBBK employee, employer). Category 1 or 2."""
    w = D(wages)
    if w <= 0:
        return ZERO, ZERO, ZERO
    _, _, row = _band(w)
    sk = D(row[3]) if skbbk else ZERO
    if category == 2:
        return ZERO, sk, D(row[4])
    return D(row[2]), sk, D(row[1])


def eis(wages):
    """(employee, employer): 0.2% each of the band's assumed (middle) wage, to the nearest 5 sen."""
    w = D(wages)
    if w <= 0:
        return ZERO, ZERO
    lower, upper, _ = _band(w)
    amt = ((lower + upper) / 2 * D("0.002") / D("0.05")).quantize(D("1"), rounding=ROUND_HALF_UP) * D("0.05")
    amt = max(amt, D("0.05"))
    return amt, amt


def hrd_levy(base, percent):
    return (D(base) * D(percent) / 100).quantize(D("0.01"), rounding=ROUND_HALF_UP)
