"""
工地账本 - 主程序
用 Flask 做 Web 应用，浏览器打开就能用。
所有页面路由都在这里。
"""
from flask import Flask, render_template, request, redirect, url_for, g, session, send_file
from db import get_db, init_db, create_default_user
from auth import login_required, hash_password
import os
import threading
import time
from datetime import datetime, timedelta

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'dev-only-change-in-production')

BACKUP_DIR = os.path.join(os.path.dirname(__file__), 'backups')


# ---------- 辅助函数 ----------

@app.before_request
def before_request():
    """每个请求前自动连接数据库，请求结束后自动关闭"""
    g.db = get_db()


@app.teardown_request
def teardown_request(exception):
    """请求结束后关闭数据库连接"""
    db = getattr(g, 'db', None)
    if db is not None:
        db.close()


def calc_status(total, settled):
    """根据总金额和已结算金额自动判断状态"""
    if settled <= 0:
        return 'unsettled'
    elif settled < total:
        return 'partial'
    else:
        return 'settled'


# ---------- 登录/登出 ----------

@app.route('/login', methods=['GET', 'POST'])
def login():
    """登录页"""
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        db = g.db
        user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if user and user['password_hash'] == hash_password(password):
            session['user_id'] = user['id']
            session['username'] = username
            return redirect(url_for('index'))
        return render_template('login.html', error='用户名或密码错误')
    return render_template('login.html', error=None)


@app.route('/logout')
def logout():
    """登出"""
    session.clear()
    return redirect(url_for('login'))


@app.route('/change-password', methods=['GET', 'POST'])
@login_required
def change_password():
    """修改密码"""
    db = g.db
    if request.method == 'POST':
        old_pw = request.form.get('old_password', '')
        new_pw = request.form.get('new_password', '')
        confirm_pw = request.form.get('confirm_password', '')
        user = db.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
        if user['password_hash'] != hash_password(old_pw):
            return render_template('change_password.html', error='原密码错误')
        if new_pw != confirm_pw:
            return render_template('change_password.html', error='两次新密码不一致')
        if len(new_pw) < 4:
            return render_template('change_password.html', error='新密码至少4位')
        db.execute('UPDATE users SET password_hash=? WHERE id=?',
                   (hash_password(new_pw), session['user_id']))
        db.commit()
        return render_template('change_password.html', success='密码修改成功')
    return render_template('change_password.html', error=None, success=None)


# ---------- 页面路由 ----------

@app.route('/')
@login_required
def index():
    """首页看板：总览所有账目"""
    db = g.db

    # 总应收 / 已结 / 未结
    row = db.execute('''
        SELECT
            COALESCE(SUM(total_amount), 0) as total_owed,
            COALESCE(SUM(settled_amount), 0) as total_settled
        FROM work_records
    ''').fetchone()
    total_owed = row['total_owed']
    total_settled = row['total_settled']
    total_unsettled = total_owed - total_settled

    # 工记录数
    work_count = db.execute('SELECT COUNT(*) as c FROM work_records').fetchone()['c']

    # 未结算工地列表
    unsettled_sites = db.execute('''
        SELECT wr.*,
               (SELECT COUNT(*) FROM chase_records WHERE work_record_id = wr.id) as chase_count
        FROM work_records wr
        WHERE wr.status != 'settled'
        ORDER BY wr.start_date DESC
    ''').fetchall()

    # 最近工记录
    recent_works = db.execute('''
        SELECT * FROM work_records ORDER BY created_at DESC LIMIT 5
    ''').fetchall()

    # 最近费用
    recent_expenses = db.execute('''
        SELECT * FROM expenses ORDER BY created_at DESC LIMIT 5
    ''').fetchall()

    # 费用汇总
    expense_total = db.execute('SELECT COALESCE(SUM(amount),0) as s FROM expenses').fetchone()['s']

    # 本月收入
    month_income = db.execute('''
        SELECT COALESCE(SUM(settle_amount),0) as s FROM settlements
        WHERE strftime('%Y-%m', settle_date) = strftime('%Y-%m','now','localtime')
    ''').fetchone()['s']

    return render_template('index.html',
        total_owed=total_owed, total_settled=total_settled,
        total_unsettled=total_unsettled, work_count=work_count,
        unsettled_sites=unsettled_sites, recent_works=recent_works,
        recent_expenses=recent_expenses, expense_total=expense_total,
        month_income=month_income)


@app.route('/work-records')
@login_required
def work_records():
    """工记录列表页"""
    db = g.db
    keyword = request.args.get('keyword', '')
    status_filter = request.args.get('status', '')

    query = '''
        SELECT wr.*,
               (SELECT COUNT(*) FROM chase_records WHERE work_record_id = wr.id) as chase_count
        FROM work_records wr
    '''
    params = []
    if keyword:
        query += " WHERE wr.site_name LIKE ? OR wr.boss_name LIKE ? OR wr.work_content LIKE ?"
        kw = f'%{keyword}%'
        params.extend([kw, kw, kw])
    if status_filter:
        if keyword:
            query += " AND"
        else:
            query += " WHERE"
        query += " wr.status = ?"
        params.append(status_filter)

    query += " ORDER BY wr.start_date DESC"
    records = db.execute(query, params).fetchall()
    return render_template('work_records.html', records=records,
        keyword=keyword, status_filter=status_filter)


@app.route('/work-records/add', methods=['GET', 'POST'])
@login_required
def add_work_record():
    """新增工记录"""
    db = g.db
    if request.method == 'POST':
        site_name = request.form.get('site_name', '').strip()
        if not site_name:
            return redirect(url_for('add_work_record'))

        boss_name = request.form.get('boss_name', '').strip()
        boss_phone = request.form.get('boss_phone', '').strip()
        start_date = request.form.get('start_date', '').strip()
        end_date = request.form.get('end_date', '').strip()
        work_days = int(request.form.get('work_days', 0) or 0)
        work_content = request.form.get('work_content', '').strip()
        pay_type = request.form.get('pay_type', 'daily')
        daily_rate = float(request.form.get('daily_rate', 0) or 0)
        notes = request.form.get('notes', '').strip()

        # 自动计算总金额
        if pay_type == 'daily':
            total_amount = work_days * daily_rate
        else:
            total_amount = float(request.form.get('total_amount', 0) or 0)

        db.execute('''
            INSERT INTO work_records
            (site_name, boss_name, boss_phone, start_date, end_date,
             work_days, work_content, pay_type, daily_rate,
             total_amount, notes)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)
        ''', (site_name, boss_name, boss_phone, start_date, end_date,
              work_days, work_content, pay_type, daily_rate,
              total_amount, notes))
        db.commit()
        return redirect(url_for('work_records'))

    return render_template('work_record_form.html', record=None)


@app.route('/work-records/<int:rid>/edit', methods=['GET', 'POST'])
@login_required
def edit_work_record(rid):
    """编辑工记录"""
    db = g.db
    if request.method == 'POST':
        site_name = request.form.get('site_name', '').strip()
        boss_name = request.form.get('boss_name', '').strip()
        boss_phone = request.form.get('boss_phone', '').strip()
        start_date = request.form.get('start_date', '').strip()
        end_date = request.form.get('end_date', '').strip()
        work_days = int(request.form.get('work_days', 0) or 0)
        work_content = request.form.get('work_content', '').strip()
        pay_type = request.form.get('pay_type', 'daily')
        daily_rate = float(request.form.get('daily_rate', 0) or 0)
        notes = request.form.get('notes', '').strip()

        if pay_type == 'daily':
            total_amount = work_days * daily_rate
        else:
            total_amount = float(request.form.get('total_amount', 0) or 0)

        db.execute('''
            UPDATE work_records SET
                site_name=?, boss_name=?, boss_phone=?, start_date=?, end_date=?,
                work_days=?, work_content=?, pay_type=?, daily_rate=?,
                total_amount=?, notes=?
            WHERE id=?
        ''', (site_name, boss_name, boss_phone, start_date, end_date,
              work_days, work_content, pay_type, daily_rate,
              total_amount, notes, rid))
        db.commit()
        return redirect(url_for('work_records'))

    record = db.execute('SELECT * FROM work_records WHERE id=?', (rid,)).fetchone()
    return render_template('work_record_form.html', record=record)


@app.route('/work-records/<int:rid>/delete', methods=['POST'])
@login_required
def delete_work_record(rid):
    """删除工记录（结算和催款记录级联删除）"""
    db = g.db
    db.execute('DELETE FROM work_records WHERE id=?', (rid,))
    db.commit()
    return redirect(url_for('work_records'))


# ---------- 结算记录 ----------

@app.route('/work-records/<int:rid>/settlements')
@login_required
def view_settlements(rid):
    """查看某条工记录的结算记录"""
    db = g.db
    record = db.execute('SELECT * FROM work_records WHERE id=?', (rid,)).fetchone()
    settlements = db.execute('''
        SELECT * FROM settlements WHERE work_record_id=? ORDER BY settle_date DESC
    ''', (rid,)).fetchall()
    return render_template('settlements.html', record=record, settlements=settlements)


@app.route('/work-records/<int:rid>/settlements/add', methods=['POST'])
@login_required
def add_settlement(rid):
    """新增结算记录"""
    db = g.db
    settle_date = request.form.get('settle_date', '').strip()
    settle_amount = float(request.form.get('settle_amount', 0) or 0)
    settle_method = request.form.get('settle_method', 'cash')
    note = request.form.get('note', '').strip()

    if not settle_date or settle_amount <= 0:
        return redirect(url_for('view_settlements', rid=rid))

    db.execute('''
        INSERT INTO settlements (work_record_id, settle_date, settle_amount, settle_method, note)
        VALUES (?,?,?,?,?)
    ''', (rid, settle_date, settle_amount, settle_method, note))

    # 更新工记录的已结算金额和状态
    total = db.execute('SELECT total_amount FROM work_records WHERE id=?', (rid,)).fetchone()['total_amount']
    settled = db.execute('SELECT COALESCE(SUM(settle_amount),0) as s FROM settlements WHERE work_record_id=?', (rid,)).fetchone()['s']
    status = calc_status(total, settled)
    db.execute('UPDATE work_records SET settled_amount=?, status=? WHERE id=?', (settled, status, rid))
    db.commit()
    return redirect(url_for('view_settlements', rid=rid))


@app.route('/settlements/<int:sid>/delete', methods=['POST'])
@login_required
def delete_settlement(sid):
    """删除结算记录，同时重算工记录状态"""
    db = g.db
    # 先查出属于哪条工记录
    row = db.execute('SELECT work_record_id FROM settlements WHERE id=?', (sid,)).fetchone()
    if row:
        wid = row['work_record_id']
        db.execute('DELETE FROM settlements WHERE id=?', (sid,))
        # 重算
        total = db.execute('SELECT total_amount FROM work_records WHERE id=?', (wid,)).fetchone()['total_amount']
        settled = db.execute('SELECT COALESCE(SUM(settle_amount),0) as s FROM settlements WHERE work_record_id=?', (wid,)).fetchone()['s']
        status = calc_status(total, settled)
        db.execute('UPDATE work_records SET settled_amount=?, status=? WHERE id=?', (settled, status, wid))
    db.commit()
    return redirect(url_for('view_settlements', rid=wid))


# ---------- 催款记录 ----------

@app.route('/work-records/<int:rid>/chases')
@login_required
def view_chases(rid):
    """查看某条工记录的催款记录"""
    db = g.db
    record = db.execute('SELECT * FROM work_records WHERE id=?', (rid,)).fetchone()
    chases = db.execute('''
        SELECT * FROM chase_records WHERE work_record_id=? ORDER BY chase_date DESC
    ''', (rid,)).fetchall()
    return render_template('chase_records.html', record=record, chases=chases)


@app.route('/work-records/<int:rid>/chases/add', methods=['POST'])
@login_required
def add_chase(rid):
    """新增催款记录"""
    db = g.db
    chase_date = request.form.get('chase_date', '').strip()
    contact_method = request.form.get('contact_method', 'phone')
    boss_response = request.form.get('boss_response', '').strip()
    boss_attitude = request.form.get('boss_attitude', 'neutral')
    result = request.form.get('result', '').strip()
    note = request.form.get('note', '').strip()

    if not chase_date:
        return redirect(url_for('view_chases', rid=rid))

    # 自动算第几次催款
    count = db.execute('SELECT COUNT(*) as c FROM chase_records WHERE work_record_id=?', (rid,)).fetchone()['c'] + 1

    db.execute('''
        INSERT INTO chase_records
        (work_record_id, chase_date, chase_count, contact_method,
         boss_response, boss_attitude, result, note)
        VALUES (?,?,?,?,?,?,?,?)
    ''', (rid, chase_date, count, contact_method, boss_response, boss_attitude, result, note))
    db.commit()
    return redirect(url_for('view_chases', rid=rid))


@app.route('/chases/<int:cid>/delete', methods=['POST'])
@login_required
def delete_chase(cid):
    """删除催款记录"""
    db = g.db
    row = db.execute('SELECT work_record_id FROM chase_records WHERE id=?', (cid,)).fetchone()
    if row:
        db.execute('DELETE FROM chase_records WHERE id=?', (cid,))
    db.commit()
    return redirect(url_for('view_chases', rid=row['work_record_id']))


# ---------- 费用记录 ----------

@app.route('/expenses')
@login_required
def expenses():
    """费用记录列表"""
    db = g.db
    expense_type = request.args.get('type', '')
    query = 'SELECT * FROM expenses'
    params = []
    if expense_type:
        query += ' WHERE expense_type=?'
        params.append(expense_type)
    query += ' ORDER BY expense_date DESC'
    records = db.execute(query, params).fetchall()
    expense_total = db.execute('SELECT COALESCE(SUM(amount),0) as s FROM expenses').fetchone()['s']
    return render_template('expenses.html', records=records,
        expense_type=expense_type, expense_total=expense_total)


@app.route('/expenses/add', methods=['POST'])
@login_required
def add_expense():
    """新增费用记录"""
    db = g.db
    expense_date = request.form.get('expense_date', '').strip()
    expense_type = request.form.get('expense_type', 'transport')
    amount = float(request.form.get('amount', 0) or 0)
    related_site = request.form.get('related_site', '').strip()
    note = request.form.get('note', '').strip()

    if not expense_date or amount <= 0:
        return redirect(url_for('expenses'))

    db.execute('''
        INSERT INTO expenses (expense_date, expense_type, amount, related_site, note)
        VALUES (?,?,?,?,?)
    ''', (expense_date, expense_type, amount, related_site, note))
    db.commit()
    return redirect(url_for('expenses'))


@app.route('/expenses/<int:eid>/delete', methods=['POST'])
@login_required
def delete_expense(eid):
    """删除费用记录"""
    db = g.db
    db.execute('DELETE FROM expenses WHERE id=?', (eid,))
    db.commit()
    return redirect(url_for('expenses'))


# ---------- 报表分析 ----------

@app.route('/reports')
@login_required
def reports():
    """报表分析页"""
    db = g.db

    # 按工地汇总
    sites = db.execute('''
        SELECT
            site_name,
            COUNT(*) as work_count,
            SUM(work_days) as total_days,
            SUM(total_amount) as total_amount,
            SUM(settled_amount) as settled_amount,
            (SUM(total_amount) - SUM(settled_amount)) as unsettled_amount,
            SUM(CASE WHEN status='settled' THEN 1 ELSE 0 END) as settled_count,
            SUM(CASE WHEN status='partial' THEN 1 ELSE 0 END) as partial_count,
            SUM(CASE WHEN status='unsettled' THEN 1 ELSE 0 END) as unsettled_count
        FROM work_records
        GROUP BY site_name
        ORDER BY unsettled_amount DESC
    ''').fetchall()

    # 按月份汇总
    monthly = db.execute('''
        SELECT
            strftime('%Y-%m', start_date) as month,
            COUNT(*) as work_count,
            SUM(work_days) as total_days,
            SUM(total_amount) as total_amount,
            SUM(settled_amount) as settled_amount
        FROM work_records
        GROUP BY month
        ORDER BY month DESC
    ''').fetchall()

    # 催款汇总：哪些工地催了几次
    chase_summary = db.execute('''
        SELECT
            wr.site_name,
            wr.boss_name,
            wr.total_amount,
            wr.settled_amount,
            (wr.total_amount - wr.settled_amount) as owed,
            COUNT(cr.id) as chase_count,
            MAX(cr.chase_date) as last_chase_date
        FROM work_records wr
        LEFT JOIN chase_records cr ON cr.work_record_id = wr.id
        WHERE wr.status != 'settled'
        GROUP BY wr.id
        ORDER BY chase_count DESC
    ''').fetchall()

    # 费用按类型汇总
    expense_by_type = db.execute('''
        SELECT
            expense_type,
            COUNT(*) as count,
            SUM(amount) as total
        FROM expenses
        GROUP BY expense_type
    ''').fetchall()

    return render_template('reports.html',
        sites=sites, monthly=monthly,
        chase_summary=chase_summary,
        expense_by_type=expense_by_type)


# ---------- 报表导出 ----------

def generate_excel(save_path=None):
    """生成 Excel 报表，返回文件路径。save_path 不传则下载到 exports 目录。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    db = get_db()
    wb = Workbook()

    header_font = Font(bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin'), right=Side(style='thin'),
        top=Side(style='thin'), bottom=Side(style='thin')
    )
    money_fmt = '#,##0.00'

    # === Sheet 1: 工记录汇总 ===
    ws1 = wb.active
    ws1.title = '工记录汇总'
    headers1 = ['工地', '老板', '电话', '开始日期', '结束日期', '天数', '工作内容', '结算方式', '日薪', '应收总额', '已结金额', '还欠金额', '催款次数', '状态']
    ws1.append(headers1)
    for col in range(1, len(headers1) + 1):
        cell = ws1.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = thin_border

    records = db.execute('''
        SELECT wr.*, (SELECT COUNT(*) FROM chase_records WHERE work_record_id = wr.id) as chase_count
        FROM work_records wr ORDER BY wr.start_date DESC
    ''').fetchall()

    status_map = {'settled': '已结清', 'partial': '部分结算', 'unsettled': '未结算'}
    pay_map = {'daily': '按天结算', 'lump': '按工程包'}

    for r in records:
        ws1.append([
            r['site_name'], r['boss_name'], r['boss_phone'],
            r['start_date'], r['end_date'], r['work_days'], r['work_content'],
            pay_map.get(r['pay_type'], r['pay_type']),
            r['daily_rate'], r['total_amount'], r['settled_amount'],
            r['total_amount'] - r['settled_amount'], r['chase_count'],
            status_map.get(r['status'], r['status'])
        ])
        for col in [10, 11, 12]:
            ws1.cell(row=ws1.max_row, column=col).number_format = money_fmt

    for col in range(1, len(headers1) + 1):
        ws1.column_dimensions[chr(64 + col)].width = 15

    # === Sheet 2: 结算记录 ===
    ws2 = wb.create_sheet('结算记录')
    headers2 = ['工地', '结算日期', '结算金额', '结算方式', '备注']
    ws2.append(headers2)
    for col in range(1, len(headers2) + 1):
        cell = ws2.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = thin_border

    settlements = db.execute('''
        SELECT s.*, wr.site_name FROM settlements s
        JOIN work_records wr ON wr.id = s.work_record_id
        ORDER BY s.settle_date DESC
    ''').fetchall()
    method_map = {'cash': '现金', 'transfer': '银行转账', 'wechat': '微信'}
    for s in settlements:
        ws2.append([s['site_name'], s['settle_date'], s['settle_amount'],
                    method_map.get(s['settle_method'], s['settle_method']), s['note']])
        ws2.cell(row=ws2.max_row, column=3).number_format = money_fmt

    for col in range(1, len(headers2) + 1):
        ws2.column_dimensions[chr(64 + col)].width = 16

    # === Sheet 3: 催款记录 ===
    ws3 = wb.create_sheet('催款记录')
    headers3 = ['工地', '老板', '第几次', '催款日期', '联系方式', '老板回复', '态度', '结果', '备注']
    ws3.append(headers3)
    for col in range(1, len(headers3) + 1):
        cell = ws3.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = thin_border

    chases = db.execute('''
        SELECT cr.*, wr.site_name, wr.boss_name FROM chase_records cr
        JOIN work_records wr ON wr.id = cr.work_record_id
        ORDER BY cr.chase_date DESC
    ''').fetchall()
    attitude_map = {'good': '说好给', 'neutral': '再等等', 'bad': '不认账'}
    contact_map = {'phone': '电话', 'face': '当面', 'wechat': '微信'}
    for c in chases:
        ws3.append([c['site_name'], c['boss_name'], c['chase_count'],
                    c['chase_date'], contact_map.get(c['contact_method'], c['contact_method']),
                    c['boss_response'], attitude_map.get(c['boss_attitude'], c['boss_attitude']),
                    c['result'], c['note']])

    for col in range(1, len(headers3) + 1):
        ws3.column_dimensions[chr(64 + col)].width = 14

    # === Sheet 4: 费用记录 ===
    ws4 = wb.create_sheet('费用记录')
    headers4 = ['日期', '类型', '金额', '关联工地', '备注']
    ws4.append(headers4)
    for col in range(1, len(headers4) + 1):
        cell = ws4.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center')
        cell.border = thin_border

    expenses = db.execute('SELECT * FROM expenses ORDER BY expense_date DESC').fetchall()
    type_map = {'transport': '交通', 'meal': '餐饮', 'tool': '工具', 'other': '其他'}
    for e in expenses:
        ws4.append([e['expense_date'], type_map.get(e['expense_type'], e['expense_type']),
                    e['amount'], e['related_site'], e['note']])
        ws4.cell(row=ws4.max_row, column=3).number_format = money_fmt

    for col in range(1, len(headers4) + 1):
        ws4.column_dimensions[chr(64 + col)].width = 16

    # 保存文件
    if save_path is None:
        filename = f'工地账本报表_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
        save_path = os.path.join(os.path.dirname(__file__), 'exports', filename)
    os.makedirs(os.path.dirname(save_path), exist_ok=True)
    wb.save(save_path)
    db.close()
    return save_path


@app.route('/export')
@login_required
def export_excel():
    """导出 Excel 报表（下载）"""
    filepath = generate_excel()
    filename = os.path.basename(filepath)
    return send_file(filepath, as_attachment=True, download_name=filename)


# ---------- 备份 ----------

def do_backup():
    """执行一次 Excel 备份，返回文件路径"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(BACKUP_DIR, f'工地账本备份_{timestamp}.xlsx')
    generate_excel(save_path=backup_path)
    # 只保留最近20份备份
    backups = sorted([f for f in os.listdir(BACKUP_DIR) if f.startswith('工地账本备份_')])
    for old in backups[:-20]:
        os.remove(os.path.join(BACKUP_DIR, old))
    return backup_path


def weekly_backup_thread():
    """每周自动备份的后台线程"""
    while True:
        now = datetime.now()
        days_until_monday = (7 - now.weekday()) % 7
        if days_until_monday == 0 and now.hour >= 1:
            days_until_monday = 7
        next_backup = datetime(now.year, now.month, now.day, 1, 0, 0) + timedelta(days=days_until_monday)
        wait_seconds = (next_backup - now).total_seconds()
        if wait_seconds < 0:
            wait_seconds = 0
        print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 下次自动备份: {next_backup.strftime('%Y-%m-%d %H:%M')}（{int(wait_seconds/3600)}小时后）")
        time.sleep(wait_seconds)
        path = do_backup()
        print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 自动备份完成: {path}")


@app.route('/backup')
@login_required
def manual_backup():
    """手动备份按钮"""
    try:
        backup_path = do_backup()
        return render_template('backup_result.html', success=True, filepath=backup_path)
    except Exception as e:
        return render_template('backup_result.html', success=False, error=str(e))


@app.route('/backups')
@login_required
def backup_list():
    """查看所有备份文件"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    files = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        fp = os.path.join(BACKUP_DIR, f)
        if os.path.isfile(fp):
            files.append({'name': f, 'size': os.path.getsize(fp), 'path': fp})
    return render_template('backup_list.html', files=files)


@app.route('/download-backup/<filename>')
@login_required
def download_backup(filename):
    """下载指定备份文件"""
    filepath = os.path.join(BACKUP_DIR, filename)
    if os.path.isfile(filepath):
        return send_file(filepath, as_attachment=True, download_name=filename)
    return redirect(url_for('backup_list'))


# ---------- 启动 ----------

# 模块加载时初始化数据库和用户（本地和 PythonAnywhere 都生效）
init_db()
_init_user = os.environ.get('INIT_USERNAME', 'admin')
_init_pass = os.environ.get('INIT_PASSWORD', 'admin123')
create_default_user(username=_init_user, password=_init_pass)

if __name__ == '__main__':
    # 只在本地直接运行时启动后台线程
    t = threading.Thread(target=weekly_backup_thread, daemon=True)
    t.start()
    print("=" * 50)
    print("  工地账本系统已启动")
    print("  浏览器打开: http://127.0.0.1:5000")
    print(f"  初始账号: {_init_user} / {_init_pass}（请登录后修改密码）")
    print("=" * 50)
    app.run(debug=False, port=int(os.environ.get('PORT', 5000)))
