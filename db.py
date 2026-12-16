"""
数据库模块：负责建表和数据库连接
像一本账本的封面，里面分几个章节（表），每章记一类账。
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), 'ledger.db')


def get_db():
    """获取数据库连接，每次请求时调用"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # 让查询结果可以按列名取值
    conn.execute("PRAGMA foreign_keys = ON")  # 开启外键约束
    return conn


def init_db():
    """建表：只在第一次运行时执行"""
    conn = get_db()
    c = conn.cursor()

    # 工记录表：记录在哪个工地、什么时间、干了什么活、多少钱
    c.execute('''
        CREATE TABLE IF NOT EXISTS work_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            site_name TEXT NOT NULL,
            boss_name TEXT DEFAULT '',
            boss_phone TEXT DEFAULT '',
            start_date TEXT NOT NULL,
            end_date TEXT DEFAULT '',
            work_days INTEGER DEFAULT 0,
            work_content TEXT DEFAULT '',
            pay_type TEXT DEFAULT 'daily',
            daily_rate REAL DEFAULT 0,
            total_amount REAL DEFAULT 0,
            settled_amount REAL DEFAULT 0,
            status TEXT DEFAULT 'unsettled',
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    ''')

    # 结算记录表：每次老板给钱时记一笔，可以部分结算多次
    c.execute('''
        CREATE TABLE IF NOT EXISTS settlements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            work_record_id INTEGER NOT NULL,
            settle_date TEXT NOT NULL,
            settle_amount REAL NOT NULL,
            settle_method TEXT DEFAULT 'cash',
            note TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (work_record_id) REFERENCES work_records(id) ON DELETE CASCADE
        )
    ''')

    # 催款记录表：每次找老板要钱时记一笔
    c.execute('''
        CREATE TABLE IF NOT EXISTS chase_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            work_record_id INTEGER NOT NULL,
            chase_date TEXT NOT NULL,
            chase_count INTEGER DEFAULT 1,
            contact_method TEXT DEFAULT 'phone',
            boss_response TEXT DEFAULT '',
            boss_attitude TEXT DEFAULT 'neutral',
            result TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime')),
            FOREIGN KEY (work_record_id) REFERENCES work_records(id) ON DELETE CASCADE
        )
    ''')

    # 用户表：登录鉴权用
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    ''')

    # 费用记录表：记录干活期间自己的开销
    c.execute('''
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            expense_date TEXT NOT NULL,
            expense_type TEXT DEFAULT 'transport',
            amount REAL NOT NULL,
            related_site TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )
    ''')

    conn.commit()
    conn.close()


def create_default_user(username='admin', password='admin123'):
    """创建默认用户（首次使用时调用）"""
    import hashlib
    conn = get_db()
    existing = conn.execute('SELECT id FROM users WHERE username=?', (username,)).fetchone()
    if not existing:
        pw_hash = hashlib.sha256(password.encode()).hexdigest()
        conn.execute('INSERT INTO users (username, password_hash) VALUES (?,?)', (username, pw_hash))
        conn.commit()
        print(f"默认用户已创建: {username} / {password}（请尽快修改密码）")
    conn.close()


if __name__ == '__main__':
    init_db()
    print("数据库初始化完成，表已创建。")
