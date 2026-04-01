"""Date parsing and formatting utilities for Brazilian legal documents."""
from datetime import datetime
from dateutil.relativedelta import relativedelta

from .text import fmt

MONTHS_PT = {
    'janeiro': 1, 'fevereiro': 2, 'março': 3, 'marco': 3,
    'abril': 4, 'maio': 5, 'junho': 6, 'julho': 7, 'agosto': 8,
    'setembro': 9, 'outubro': 10, 'novembro': 11, 'dezembro': 12
}


def parse_dmy(day, month_str, year):
    """Parse day/month-name/year into DD/MM/YYYY string."""
    mon = MONTHS_PT.get(month_str.lower().rstrip('ç').rstrip('c'))
    if not mon:
        mon = MONTHS_PT.get(month_str.lower())
    if mon:
        try:
            return fmt(datetime(int(year), mon, int(day)))
        except Exception:
            pass
    return ''


def minus5(date_str):
    """Subtract 5 years from a DD/MM/YYYY date string."""
    try:
        dt = datetime.strptime(date_str, '%d/%m/%Y')
        return fmt(dt - relativedelta(years=5))
    except Exception:
        return ''
