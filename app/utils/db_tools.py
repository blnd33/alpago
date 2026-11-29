# app/utils/db_tools.py
"""
أدوات بسيطة للحفاظ على تطابق الجداول مع الموديلات.

db.create_all() ينشئ الجداول الناقصة لكنه لا يضيف الأعمدة الجديدة
إلى جدول موجود مسبقاً — هذه الدالة تسد تلك الفجوة بأمان.
"""

from sqlalchemy import inspect, text


def ensure_columns(db, table_name, columns):
    """
    يضيف الأعمدة الناقصة إلى جدول موجود.

    columns: {'column_name': 'FLOAT DEFAULT 0', ...}
             استخدم صيغة DDL متوافقة (FLOAT / INTEGER / BOOLEAN DEFAULT FALSE ...)

    ترجع قائمة بأسماء الأعمدة التي أُضيفت فعلاً.
    """
    added = []
    try:
        inspector = inspect(db.engine)

        if table_name not in inspector.get_table_names():
            return added

        existing = {col['name'] for col in inspector.get_columns(table_name)}

        for name, ddl in columns.items():
            if name in existing:
                continue
            db.session.execute(text(f'ALTER TABLE {table_name} ADD COLUMN {name} {ddl}'))
            added.append(name)

        if added:
            db.session.commit()
            print(f'🛠️  {table_name}: added columns -> {", ".join(added)}')

    except Exception as e:
        db.session.rollback()
        print(f'⚠️  ensure_columns({table_name}) failed: {e}')

    return added
