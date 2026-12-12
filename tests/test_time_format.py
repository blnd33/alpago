"""12-hour clock formatting used everywhere a time is shown.

Display text starts with an invisible left-to-right mark (U+200E) so "8:00 PM" is not drawn as
"PM 8:00" on Arabic/Kurdish (RTL) pages; plain=True leaves it out for files (CSV, PDF, Sheets).

    py tests/test_time_format.py
"""
import os
import sys
from datetime import datetime, time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.utils.formatting import format_clock, format_hour  # noqa: E402
from app.utils.hours import hour_label  # noqa: E402

M = '\u200e'  # left-to-right mark

CASES = [
    # (callable, args, expected)
    (format_hour, (0,), M + '12:00 AM'),
    (format_hour, (1,), M + '1:00 AM'),
    (format_hour, (11,), M + '11:00 AM'),
    (format_hour, (12,), M + '12:00 PM'),
    (format_hour, (13,), M + '1:00 PM'),
    (format_hour, (23,), M + '11:00 PM'),
    (format_hour, (24,), M + '12:00 AM'),
    (format_hour, ('20',), M + '8:00 PM'),
    (format_hour, (None,), ''),
    (format_hour, ('x',), ''),
    (hour_label, (25,), M + '1:00 AM'),
    (format_hour, (10, True), M + '10 AM'),
    (format_hour, (0, True), M + '12 AM'),
    (format_clock, (datetime(2026, 12, 12, 20, 5),), M + '8:05 PM'),
    (format_clock, (datetime(2026, 12, 12, 0, 30),), M + '12:30 AM'),
    (format_clock, (time(12, 45),), M + '12:45 PM'),
    (format_clock, (9,), M + '9:00 AM'),
    (format_clock, (None,), ''),
    (format_clock, (datetime(2026, 12, 12, 20, 5), '%Y-%m-%d'), M + '2026-12-12 8:05 PM'),
    (format_clock, (datetime(2026, 12, 12, 7, 0), '%d %b %Y,'), M + '12 Dec 2026, 7:00 AM'),
    # plain text for files: no mark
    (lambda v, f=None: format_clock(v, f, plain=True), (datetime(2026, 12, 12, 20, 5), '%Y-%m-%d'), '2026-12-12 8:05 PM'),
    (lambda h: format_hour(h, plain=True), (13,), '1:00 PM'),
]

failures = 0
for fn, args, want in CASES:
    got = fn(*args)
    ok = got == want
    failures += not ok
    print('ok  ' if ok else 'FAIL', f'{fn.__name__}{args!r} -> {got!r}' + ('' if ok else f' (want {want!r})'))

print(f'\n{failures} failure(s)')
sys.exit(1 if failures else 0)
