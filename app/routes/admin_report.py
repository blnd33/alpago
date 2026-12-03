"""Admin: download the monthly PDF report, or email it now."""
from datetime import date

from flask import request, redirect, url_for, flash, Response
from flask_login import login_required

from app import db
from app.models.settings import Settings
from app.routes.admin import admin_bp
from app.services import monthly_report as mr
from app.services.activity_service import log_activity
from app.utils.permissions import permission_required


def _month():
    return mr.parse_month(request.values.get('month')) or mr.previous_month()


@admin_bp.route('/reports/monthly.pdf')
@login_required
@permission_required('can_view_reports')
def monthly_report_pdf():
    y, m = _month()
    if date(y, m, 1) > date.today():
        y, m = mr.previous_month()
    data = mr.collect(y, m)
    disposition = 'attachment' if request.args.get('download') == '1' else 'inline'
    return Response(mr.build_pdf(data), mimetype='application/pdf',
                    headers={'Content-Disposition': f'{disposition}; filename="{mr.filename(data)}"',
                             'Cache-Control': 'no-store'})


@admin_bp.route('/reports/monthly/send', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def monthly_report_send():
    s = Settings.query.first()
    if 'report_emails' in request.form:          # use what is in the box, even before Save
        s.report_emails = ', '.join(mr.recipients(Settings(report_emails=request.form.get('report_emails')))) or None
        db.session.commit()
    y, m = _month()
    to = mr.recipients(s)
    try:
        data = mr.send(y, m, to)
    except mr.ReportError as exc:
        flash(str(exc), 'warning')
    else:
        try:
            log_activity(action='send_monthly_report', entity_type='settings', entity_id=s.id,
                         title='Sent monthly report', note=f'{data["label"]} to {", ".join(to)}', payment_method='system')
        except Exception as exc:
            print('Activity log error:', exc)
        flash(f'The {data["label"]} report was emailed to {", ".join(to)}.', 'success')
    return redirect(url_for('admin.manage_settings') + '#report')
