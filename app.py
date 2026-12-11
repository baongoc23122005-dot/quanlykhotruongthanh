from flask import Flask, render_template, request, redirect, jsonify, Response, flash
import sqlite3
import csv
from io import StringIO
import datetime
import os
from pathlib import Path
from abc_logic import init_abc, abc_rows, plan, convenience, DEMO, PREFERENCE, candidates

DB = Path(os.environ.get("WAREHOUSE_DB", str(Path(__file__).with_name("warehouse.db"))))
DB.parent.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'he_thong_kho_demo_super_secret_key')

def init_db():
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    
    c.execute('''CREATE TABLE IF NOT EXISTS Users (id INTEGER PRIMARY KEY, username TEXT UNIQUE, password TEXT, role TEXT, is_active INTEGER DEFAULT 1)''')
    c.execute('''CREATE TABLE IF NOT EXISTS Tasks (
                    id INTEGER PRIMARY KEY, worker_id INTEGER, item_code TEXT, 
                    quantity INTEGER DEFAULT 1, scanned_qty INTEGER DEFAULT 0,
                    task_type TEXT DEFAULT 'Xuất', status TEXT,
                    target_slot TEXT, created_at TEXT, completed_at TEXT
                )''')
                
    # BỎ CỘT max_capacity
    c.execute('''CREATE TABLE IF NOT EXISTS Inventory (
                    id INTEGER PRIMARY KEY, item_code TEXT UNIQUE, item_name TEXT, 
                    quantity INTEGER DEFAULT 0
                )''')
                
    c.execute('''CREATE TABLE IF NOT EXISTS WarehouseMap (
                    id INTEGER PRIMARY KEY, slot_code TEXT UNIQUE, item_code TEXT,
                    zone TEXT, row_num INTEGER, shelf TEXT, pos INTEGER
                )''')
    
    c.execute("SELECT COUNT(*) FROM WarehouseMap")
    fresh = c.fetchone()[0] == 0
    if fresh:
        for z in ['A', 'B', 'C', 'D']:
            for r in [1, 2]:
                for s in ['Trên', 'Dưới']:
                    for p in range(1, 11):
                        slot_code = f"{z}-{r}-{s}-{p}"
                        c.execute("INSERT INTO WarehouseMap (slot_code, zone, row_num, shelf, pos) VALUES (?, ?, ?, ?, ?)", (slot_code, z, r, s, p))
        
        c.execute("INSERT OR IGNORE INTO Users (username, password, role, is_active) VALUES ('congnhan1', '123456', 'Worker', 1)")
        c.execute("INSERT OR IGNORE INTO Users (username, password, role, is_active) VALUES ('quanly1', '123456', 'Manager', 1)")
        
        c.execute("INSERT OR IGNORE INTO Inventory (item_code, item_name, quantity) VALUES ('SP-BAN-1', 'Bàn Làm Việc', 15)")
        c.execute("INSERT OR IGNORE INTO Inventory (item_code, item_name, quantity) VALUES ('SP-GHEGO-2', 'Ghế Xoay', 5)")
        c.execute("INSERT OR IGNORE INTO Inventory (item_code, item_name, quantity) VALUES ('SP-GHEGO-1', 'Ghế Gỗ Cao Cấp', 1)")
        
        for i in range(1, 11): c.execute(f"UPDATE WarehouseMap SET item_code='SP-BAN-1' WHERE slot_code='C-1-Trên-{i}'")
        for i in range(1, 6): c.execute(f"UPDATE WarehouseMap SET item_code='SP-BAN-1' WHERE slot_code='C-1-Dưới-{i}'")
        for i in range(1, 6): c.execute(f"UPDATE WarehouseMap SET item_code='SP-GHEGO-2' WHERE slot_code='B-2-Dưới-{i}'")
        c.execute("UPDATE WarehouseMap SET item_code='SP-GHEGO-1' WHERE slot_code='A-1-Trên-1'")
        
    init_abc(c, fresh)
    conn.commit()
    conn.close()

with app.app_context():
    init_db()

@app.route('/', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        conn = sqlite3.connect(DB)
        c = conn.cursor()
        c.execute("SELECT role, is_active FROM Users WHERE username=? AND password=?", (username, password))
        result = c.fetchone()
        conn.close()
        
        if result:
            if result[1] == 0: error = "Tài khoản bị khóa!"
            else: return redirect('/scanner') if result[0] == 'Worker' else redirect('/dashboard')
        else: error = "Sai tài khoản hoặc mật khẩu!"
    return render_template('login.html', error=error)

@app.route('/settings')
def settings():
    return dashboard_context('settings.html')

@app.route('/dashboard', methods=['GET', 'POST'])
def dashboard():
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    
    if request.method == 'POST':
        try:
            worker_id=request.form.get('worker_id','').strip()
            item_code=request.form.get('item_code','').strip()
            quantity=int(request.form.get('quantity','0'))
            task_type=request.form.get('task_type')
            if not worker_id or task_type not in ('Nhập','Xuất') or not 1<=quantity<=160:
                raise ValueError('Lệnh hoặc số lượng không hợp lệ.')
            c.execute('BEGIN IMMEDIATE')
            result=plan(c,item_code,task_type,quantity)
            if 'error' in result: raise ValueError(result['error'])
            codes=[x['code'] for x in result['slots']]
            if request.form.get('confirmed_slots','') != '|'.join(codes):
                raise ValueError('Vui lòng xem và xác nhận lại gợi ý vị trí (có thể kho đã thay đổi).')
            now_str=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            c.execute("INSERT INTO Tasks (worker_id,item_code,quantity,scanned_qty,task_type,target_slot,status,created_at) VALUES (?,?,?,0,?,?,'Pending',?)",(worker_id,item_code,quantity,task_type,', '.join(codes),now_str))
            task_id=c.lastrowid
            c.executemany('INSERT INTO TaskSlots(task_id,seq,slot_code) VALUES (?,?,?)',[(task_id,i,code) for i,code in enumerate(codes)])
            conn.commit()
            flash(f'Đã xác nhận và gửi lệnh {task_type} {quantity} sản phẩm {item_code} xuống PDA. Ô đầu: {codes[0]}','success')
        except (ValueError,sqlite3.IntegrityError) as e:
            conn.rollback(); flash(str(e),'warning')
        finally:
            conn.close()
        return redirect('/dashboard')

    conn.close()
    return dashboard_context('dashboard.html')

def dashboard_context(template):
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    c.execute('BEGIN')
    c.execute("SELECT status, COUNT(*) FROM Tasks GROUP BY status")
    stats = dict(c.fetchall())
    completed, pending = stats.get('Completed', 0), stats.get('Pending', 0)
    
    c.execute("SELECT id, worker_id, item_code, quantity, scanned_qty, task_type, status, created_at, completed_at, target_slot FROM Tasks ORDER BY id DESC")
    raw_tasks = c.fetchall()
    tasks = []
    for t in raw_tasks:
        duration_str = "-"
        if t[6] == 'Completed' and t[7] and t[8]:
            try:
                fmt = '%Y-%m-%d %H:%M:%S'
                diff = int((datetime.datetime.strptime(t[8], fmt) - datetime.datetime.strptime(t[7], fmt)).total_seconds())
                duration_str = f"{diff // 60} p {diff % 60} s" if diff >= 60 else f"{diff} giây"
            except: duration_str = "N/A"
        tasks.append({'id': t[0], 'worker_id': t[1], 'item_code': t[2], 'quantity': t[3], 'scanned_qty': t[4], 'task_type': t[5], 'status': t[6], 'duration': duration_str, 'slot': t[9]})

    c.execute("SELECT id, username, role, is_active FROM Users")
    users = c.fetchall()

    c.execute("SELECT id, item_code, item_name, quantity FROM Inventory ORDER BY id DESC")
    inventories = c.fetchall()

    c.execute("SELECT zone, COUNT(item_code) FROM WarehouseMap WHERE item_code IS NOT NULL GROUP BY zone")
    zone_stats = dict(c.fetchall())
    for z in ['A', 'B', 'C', 'D']:
        if z not in zone_stats: zone_stats[z] = 0

    c.execute("SELECT slot_code, item_code, zone, row_num, shelf, pos, blocked FROM WarehouseMap ORDER BY zone,row_num,CASE shelf WHEN 'Trên' THEN 0 ELSE 1 END,pos")
    map_raw = c.fetchall()
    c.execute("SELECT slot_code FROM TaskSlots WHERE done=0")
    reserved = {r[0] for r in c.fetchall()}
    abc, total_picks = abc_rows(c)
    abc_by_code = {r["code"]:r for r in abc}
    for r in abc: r["current"] = [m[0] for m in map_raw if m[1]==r["code"]]
    c.execute("SELECT period FROM ABCMeta WHERE id=1")
    period = c.fetchone()[0]
    summary = {k: {"count":sum(r["cls"]==k for r in abc),"picks":sum((r["picks"] or 0) for r in abc if r["cls"]==k)} for k in ("A","B","C","—")}
    map_data = {}
    for row in map_raw:
        z, r, s = row[2], row[3], row[4]
        if z not in map_data: map_data[z] = {}
        if r not in map_data[z]: map_data[z][r] = {}
        if s not in map_data[z][r]: map_data[z][r][s] = []
        map_data[z][r][s].append({'code': row[0], 'item': row[1], 'pos': row[5], 'level':convenience(r,s), 'reserved': row[0] in reserved, 'blocked': row[6], 'cls':abc_by_code.get(row[1],{}).get('cls','—')})

    conn.close()
    return render_template(template, live=request.args.get('live') == '1', completed=completed, pending=pending, tasks=tasks, users=users, inventories=inventories, map_data=map_data, zone_stats=zone_stats, abc=abc, abc_by_code=abc_by_code, total_picks=total_picks, period=period, summary=summary, preferences=PREFERENCE)

# ... (Toàn bộ các hàm scanner, api_confirm, reset, manage_inventory, export, ... giữ nguyên như file cũ của em) ...

@app.route('/api/abc/plan')
def api_plan():
    try:
        qty=int(request.args.get('quantity','1'))
        kind=request.args.get('task_type','Nhập')
        if kind not in ('Nhập','Xuất') or not 1<=qty<=160: raise ValueError()
    except ValueError:
        return jsonify(error='Số lượng hoặc loại lệnh không hợp lệ.'),400
    with sqlite3.connect(DB) as conn:
        return jsonify(plan(conn.cursor(),request.args.get('item_code','').strip(),kind,qty))

@app.route('/abc/update', methods=['POST'])
def update_abc():
    with sqlite3.connect(DB) as conn:
        c=conn.cursor()
        c.execute('SELECT item_code FROM Inventory')
        codes=[r[0] for r in c.fetchall()]
        try:
            values=[]
            for code in codes:
                if 'pick_'+code not in request.form:
                    continue
                raw=request.form['pick_'+code].strip()
                n=int(raw) if raw else None
                if n is not None and not 0<=n<=10000000: raise ValueError()
                values.append((code,n))
            c.executemany('INSERT OR REPLACE INTO ABCPicking VALUES (?,?)',values)
            c.execute('UPDATE ABCMeta SET period=? WHERE id=1',(request.form.get('period','').strip()[:100] or 'Kỳ minh họa 30 ngày',))
            flash('Đã lưu dữ liệu và cập nhật phân nhóm ABC.','success')
        except ValueError:
            flash('Tần suất picking phải là số nguyên không âm hoặc để trống nếu thiếu lịch sử.','danger')
    return redirect('/settings')

def next_task(c):
    c.execute("SELECT t.id,t.item_code,i.item_name,t.quantity,t.scanned_qty,t.task_type FROM Tasks t LEFT JOIN Inventory i ON t.item_code=i.item_code WHERE t.status='Pending' ORDER BY t.id LIMIT 1")
    task=c.fetchone()
    if not task: return None,None
    c.execute('SELECT slot_code FROM TaskSlots WHERE task_id=? AND done=0 ORDER BY seq LIMIT 1',(task[0],))
    slot=c.fetchone()
    # Lệnh cũ từ phiên bản trước không có giữ chỗ: dùng quy tắc gợi ý hiện hành.
    if not slot:
        result=plan(c,task[1],task[5],1)
        return task, (result.get('slots') or [{}])[0].get('code')
    return task,slot[0]

def scanner_context():
    with sqlite3.connect(DB) as conn:
        c=conn.cursor(); c.execute('BEGIN'); task,loc=next_task(c)
        rows,_=abc_rows(c); by_code={r['code']:r['cls'] for r in rows}
        c.execute("SELECT item_code FROM Tasks WHERE status='Completed' ORDER BY id DESC LIMIT 3")
        history_tasks=[r[0] for r in c.fetchall()]
        info=dict(id=task[0] if task else None, code=task[1] if task else 'HẾT LỆNH', name=task[2] if task else '', quantity=task[3] if task else 0,scanned_qty=task[4] if task else 0,task_type=task[5] if task else 'Xuất',location=loc or ('KHÔNG TÌM THẤY' if task else 'Chờ lệnh mới'),cls=by_code.get(task[1],'—') if task else '—',ready=bool(task and loc))
    return info, history_tasks

@app.route('/scanner')
def scanner():
    info, history_tasks = scanner_context()
    return render_template('scanner.html',task=info,history_tasks=history_tasks)

@app.route('/api/scanner/state')
def scanner_state():
    info, _ = scanner_context()
    response = jsonify(info)
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/api/confirm',methods=['POST'])
def api_confirm():
    data=request.get_json(silent=True) or {}
    with sqlite3.connect(DB) as conn:
        c=conn.cursor(); c.execute('BEGIN IMMEDIATE')
        task,loc=next_task(c)
        if not task or not loc or data.get('task_id')!=task[0] or data.get('item_code')!=task[1] or data.get('slot_code')!=loc:
            return jsonify(status='error',message='Lệnh, mã hàng hoặc tọa độ không khớp; hãy tải lại PDA.'),409
        tid,code,_,qty,scanned,kind=task
        c.execute('SELECT item_code,blocked FROM WarehouseMap WHERE slot_code=?',(loc,))
        row=c.fetchone()
        if not row or row[1] or (kind=='Nhập' and row[0] is not None) or (kind=='Xuất' and row[0]!=code):
            return jsonify(status='error',message='Ô đã thay đổi hoặc không còn hợp lệ.'),409
        if kind=='Xuất':
            c.execute('UPDATE Inventory SET quantity=quantity-1 WHERE item_code=? AND quantity>0',(code,))
            if c.rowcount!=1: return jsonify(status='error',message='Không đủ tồn kho.'),409
            c.execute('UPDATE WarehouseMap SET item_code=NULL WHERE slot_code=?',(loc,))
        else:
            c.execute('UPDATE Inventory SET quantity=quantity+1 WHERE item_code=?',(code,))
            c.execute('UPDATE WarehouseMap SET item_code=? WHERE slot_code=?',(code,loc))
        now=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        c.execute('UPDATE TaskSlots SET done=1 WHERE task_id=? AND slot_code=? AND done=0',(tid,loc))
        c.execute('INSERT INTO MovementLog(task_id,item_code,slot_code,task_type,confirmed_at) VALUES (?,?,?,?,?)',(tid,code,loc,kind,now))
        n=scanned+1
        if n>=qty:
            c.execute("UPDATE Tasks SET scanned_qty=?,status='Completed',completed_at=? WHERE id=?",(n,now,tid))
        else: c.execute('UPDATE Tasks SET scanned_qty=? WHERE id=?',(n,tid))
        return jsonify(status='success',message=f'Thành công 1 SP ({n}/{qty})!')

@app.route('/reset')
def reset_db():
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    for table in ("TaskSlots","ABCPicking","ABCMeta","MovementLog"):
        c.execute(f"DROP TABLE IF EXISTS {table}")
    c.execute("DROP TABLE IF EXISTS WarehouseMap")
    c.execute("DROP TABLE IF EXISTS Tasks")
    c.execute("DROP TABLE IF EXISTS Inventory")
    conn.commit()
    conn.close()
    init_db()
    return redirect('/dashboard')

@app.route('/inventory/manage', methods=['POST'])
def manage_inventory():
    item_code = request.form['item_code']
    item_name = request.form['item_name']
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    try:
        c.execute("INSERT INTO Inventory (item_code, item_name, quantity) VALUES (?, ?, 0)", (item_code, item_name))
    except sqlite3.IntegrityError:
        c.execute("UPDATE Inventory SET item_name=? WHERE item_code=?", (item_name, item_code))
    conn.commit()
    conn.close()
    return redirect('/dashboard')

@app.route('/admin/add_user', methods=['POST'])
def add_user():
    username = request.form['username']
    password = request.form['password']
    role = request.form['role']
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    try:
        c.execute("INSERT INTO Users (username, password, role, is_active) VALUES (?, ?, ?, 1)", (username, password, role))
        conn.commit()
    except sqlite3.IntegrityError: pass 
    conn.close()
    return redirect('/dashboard')

@app.route('/admin/toggle_user/<int:user_id>')
def toggle_user(user_id):
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    c.execute("UPDATE Users SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id=?", (user_id,))
    conn.commit()
    conn.close()
    return redirect('/dashboard')

@app.route('/export')
def export_csv():
    conn = sqlite3.connect(DB)
    c = conn.cursor()
    c.execute("SELECT id, worker_id, item_code, quantity, task_type, status, created_at, completed_at FROM Tasks ORDER BY id DESC")
    tasks = c.fetchall()
    conn.close()

    si = StringIO()
    si.write('\ufeff') 
    cw = csv.writer(si)
    cw.writerow(['ID Lệnh', 'Mã Nhân Viên', 'Mã Hàng', 'Số Lượng', 'Loại Lệnh', 'Trạng Thái', 'Thời Gian Tạo', 'Hoàn Thành'])
    
    for task in tasks:
        cw.writerow([f"#{task[0]}", f"Worker {task[1]}", task[2], task[3], task[4], task[5], task[6], task[7]])
    
    return Response(si.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment;filename=Lich_Su_Cong_Viec.csv"})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '5000')), debug=False)
