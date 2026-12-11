"""Module ABC minh họa theo tần suất picking, độc lập với mã khu vật lý."""
from itertools import groupby

# Dữ liệu tổng hợp giả định cho một kỳ 30 ngày, không phải số liệu TTF.
DEMO = [
    ('SP-BANTRON-1', 'Bàn tròn', 330),
    ('SP-BAN-1', 'Bàn Làm Việc', 270),
    ('SP-GHEGO-1', 'Ghế Gỗ Cao Cấp', 200),
    ('SP-GHEGO-2', 'Ghế Xoay', 90),
    ('SP-TU-1', 'Tủ gỗ', 60),
    ('SP-KE-1', 'Kệ sách', 20),
    ('SP-BANTV-1', 'Kệ TV', 12),
    ('SP-BANGHE-1', 'Bàn trang điểm', 8),
    ('SP-TUDAU-1', 'Tủ đầu giường', 6),
    ('SP-GIUONG-1', 'Giường gỗ', 4),
]
PREFERENCE = {'A': 'Cao', 'B': 'Trung bình', 'C': 'Thấp'}
ORDER = {'A': ['Cao','Trung bình','Thấp'], 'B': ['Trung bình','Thấp','Cao'], 'C': ['Thấp','Trung bình','Cao']}

def classify(rows):
    """rows: (code, name, picking or None). Giữ đồng hạng, kể cả khi vượt ngưỡng."""
    known = sorted([r for r in rows if r[2] is not None and r[2]>0], key=lambda r: (-r[2],r[0]))
    total = sum(r[2] for r in known)
    out, cum = [], 0
    for _, group in groupby(known, key=lambda r:r[2]):
        cls = 'A' if cum*100 < total*80 else 'B' if cum*100 < total*95 else 'C'
        for code,name,n in group:
            cum += n
            out.append(dict(code=code,name=name,picks=n,share=n/total*100,cum=cum/total*100,cls=cls))
    for code,name,n in sorted([r for r in rows if not r[2]],key=lambda r:r[0]):
        # 0 là có dữ liệu nhưng không phát sinh lượt; chỉ phân C nếu kỳ có tổng >0.
        cls = 'C' if n == 0 and total else '—'
        out.append(dict(code=code,name=name,picks=n,share=0 if n==0 and total else None,cum=100 if n==0 and total else None,cls=cls))
    return out,total

def convenience(row, shelf):
    # Giả định minh họa, không phải đo đạc mặt bằng thực tế.
    return 'Cao' if row == 1 and shelf == 'Dưới' else 'Thấp' if row == 2 and shelf == 'Trên' else 'Trung bình'

def init_abc(c, fresh):
    c.execute('CREATE TABLE IF NOT EXISTS ABCPicking (item_code TEXT PRIMARY KEY, picks INTEGER CHECK(picks>=0))')
    c.execute('CREATE TABLE IF NOT EXISTS ABCMeta (id INTEGER PRIMARY KEY CHECK(id=1), period TEXT)')
    c.execute('CREATE TABLE IF NOT EXISTS TaskSlots (task_id INTEGER, seq INTEGER, slot_code TEXT, done INTEGER DEFAULT 0, PRIMARY KEY(task_id,seq))')
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS unique_reserved_slot ON TaskSlots(slot_code) WHERE done=0')
    c.execute('CREATE TABLE IF NOT EXISTS MovementLog (id INTEGER PRIMARY KEY, task_id INTEGER, item_code TEXT, slot_code TEXT, task_type TEXT, confirmed_at TEXT)')
    c.execute('PRAGMA table_info(WarehouseMap)')
    if 'blocked' not in [r[1] for r in c.fetchall()]:
        c.execute('ALTER TABLE WarehouseMap ADD COLUMN blocked INTEGER DEFAULT 0')
    if fresh:
        c.execute("INSERT OR REPLACE INTO ABCMeta VALUES (1,'Kỳ minh họa 30 ngày')")
        for code,name,n in DEMO:
            c.execute('INSERT OR IGNORE INTO Inventory(item_code,item_name,quantity) VALUES (?,?,0)',(code,name))
            c.execute('INSERT OR REPLACE INTO ABCPicking VALUES (?,?)',(code,n))
    else:
        c.execute("INSERT OR IGNORE INTO ABCMeta VALUES (1,'Chưa thiết lập kỳ giả định')")

def abc_rows(c):
    c.execute('SELECT i.item_code,i.item_name,p.picks FROM Inventory i LEFT JOIN ABCPicking p ON i.item_code=p.item_code')
    return classify(c.fetchall())

def candidates(c, code, kind, cls):
    cond = 'w.item_code IS NULL' if kind=='Nhập' else 'w.item_code = ?'
    args = () if kind=='Nhập' else (code,)
    c.execute(f'''SELECT w.slot_code,w.zone,w.row_num,w.shelf,w.pos FROM WarehouseMap w
                WHERE {cond} AND COALESCE(w.blocked,0)=0 AND NOT EXISTS
                (SELECT 1 FROM TaskSlots t WHERE t.slot_code=w.slot_code AND t.done=0)
                ORDER BY w.zone,w.row_num,w.shelf,w.pos''',args)
    slots = [dict(code=s,zone=z,level=convenience(r,h)) for s,z,r,h,p in c.fetchall()]
    if kind=='Nhập' and cls in ORDER:
        slots.sort(key=lambda s:ORDER[cls].index(s['level']))
    return slots

def plan(c, code, kind, qty):
    rows,_=abc_rows(c)
    item=next((r for r in rows if r['code']==code),None)
    if item is None:
        return dict(error='Mã SKU chưa được khai báo.')
    cls=item['cls']; pref=PREFERENCE.get(cls)
    if kind=='Xuất':
        c.execute('SELECT quantity FROM Inventory WHERE item_code=?',(code,))
        stock=c.fetchone()[0]
        if qty>stock: return dict(error=f'Không đủ tồn kho: hiện còn {stock} sản phẩm.')
    slots=candidates(c,code,kind,cls)
    if qty<=0 or qty>len(slots):
        return dict(error=f'Không đủ ô hợp lệ chưa giữ chỗ: hiện có {len(slots)} ô.')
    selected=slots[:qty]
    if kind=='Xuất':
        reason='Lấy tại vị trí đang lưu SKU; ABC không thay đổi vị trí thực tế.'
    elif not pref:
        reason='Chưa phân loại ABC: dùng thứ tự cấp ô thông thường; điều phối kiểm tra.'
    elif any(s['level']!=pref for s in selected):
        reason=f'Ngoại lệ: không đủ ô mức {pref.lower()}; bổ sung ô thay thế còn trống theo thứ tự ưu tiên.'
    else:
        reason=f'SKU nhóm {cls}: ưu tiên ô có mức thuận tiện {pref.lower()}.'
    return dict(cls=cls,name=item['name'],preferred=pref or 'Thông thường',slots=selected,reason=reason)
