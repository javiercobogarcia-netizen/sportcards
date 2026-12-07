import sqlite3
import os
from werkzeug.security import generate_password_hash, check_password_hash

DATA_DIR = os.getenv('DATA_DIR', os.path.dirname(__file__))
DB_PATH = os.path.join(DATA_DIR, 'sportcards.db')

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def _seed_if_empty(conn):
    c = conn.cursor()
    c.execute('SELECT COUNT(*) FROM users')
    if c.fetchone()[0] == 0:
        # Ensure all tables exist before seeding
        c.executescript('''
            CREATE TABLE IF NOT EXISTS sealed_products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER DEFAULT 1,
                name TEXT NOT NULL,
                sport TEXT,
                year INTEGER,
                brand TEXT,
                product_type TEXT DEFAULT 'hobby_box',
                quantity INTEGER DEFAULT 1,
                purchase_price REAL,
                purchase_date TEXT,
                sale_price REAL,
                sale_date TEXT,
                market_price REAL,
                status TEXT DEFAULT 'sealed',
                photo TEXT,
                notes TEXT,
                quantity_sold INTEGER DEFAULT 0,
                quantity_traded INTEGER DEFAULT 0,
                traded_in_trade_id INTEGER,
                created_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );
        ''')
        seed_path = os.path.join(os.path.dirname(__file__), 'seed_data.sql')
        if os.path.exists(seed_path):
            with open(seed_path, 'r', encoding='utf-8') as f:
                conn.executescript(f.read())
            conn.commit()

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            player TEXT NOT NULL,
            year INTEGER,
            sport TEXT,
            team TEXT,
            set_name TEXT,
            variant TEXT,
            card_number TEXT,
            numbering TEXT,
            graded INTEGER DEFAULT 0,
            grading_company TEXT,
            grade TEXT,
            photo_front TEXT,
            photo_back TEXT,
            purchase_price REAL,
            purchase_date TEXT,
            sale_price REAL,
            sale_date TEXT,
            status TEXT DEFAULT 'owned',
            market_price REAL,
            market_price_updated TEXT,
            qr_code TEXT,
            notes TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            gemini_raw TEXT,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            card_id INTEGER NOT NULL,
            price REAL,
            source TEXT,
            recorded_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (card_id) REFERENCES cards(id)
        );

        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            trade_date TEXT,
            notes TEXT,
            counterpart TEXT,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );

        CREATE TABLE IF NOT EXISTS trade_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id INTEGER NOT NULL,
            card_id INTEGER,
            sealed_id INTEGER,
            item_type TEXT DEFAULT 'card',
            direction TEXT NOT NULL,
            player TEXT,
            description TEXT,
            value REAL,
            assigned_cost REAL,
            FOREIGN KEY (trade_id) REFERENCES trades(id),
            FOREIGN KEY (card_id) REFERENCES cards(id)
        );
    ''')
    # Migraciones para bases de datos antiguas
    migrations = [
        'ALTER TABLE cards ADD COLUMN user_id INTEGER DEFAULT 1',
        'ALTER TABLE cards ADD COLUMN personal_collection INTEGER DEFAULT 0',
        'ALTER TABLE cards ADD COLUMN traded_in_trade_id INTEGER',
        'ALTER TABLE cards ADD COLUMN cert_number TEXT',
        # Un trade puede incluir material sellado, no solo cartas
        'ALTER TABLE trade_cards ADD COLUMN sealed_id INTEGER',
        "ALTER TABLE trade_cards ADD COLUMN item_type TEXT DEFAULT 'card'",
        # Coste que hereda cada pieza recibida, repartido desde lo que entrego
        'ALTER TABLE trade_cards ADD COLUMN assigned_cost REAL',
    ]
    for sql in migrations:
        try:
            c.execute(sql)
            conn.commit()
        except Exception:
            pass
    conn.commit()
    _seed_if_empty(conn)
    conn.close()

# --- Usuarios ---

def create_user(username, password):
    conn = get_db()
    c = conn.cursor()
    try:
        c.execute('INSERT INTO users (username, password_hash) VALUES (?, ?)',
                  (username.strip().lower(), generate_password_hash(password)))
        user_id = c.lastrowid
        conn.commit()
        conn.close()
        return user_id, None
    except sqlite3.IntegrityError:
        conn.close()
        return None, 'El usuario ya existe'

def get_user_by_username(username):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE username = ?', (username.strip().lower(),))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None

def verify_user(username, password):
    user = get_user_by_username(username)
    if not user:
        return None
    if check_password_hash(user['password_hash'], password):
        return user
    return None

def get_user(user_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT id, username, created_at FROM users WHERE id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None

def get_all_users():
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT id, username, created_at FROM users ORDER BY id')
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

# --- Cartas ---

def get_stats(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'WHERE user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    c.execute(f'''
        SELECT
            COUNT(*) as total_cards,
            SUM(CASE WHEN status='owned' THEN 1 ELSE 0 END) as owned,
            SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END) as sold,
            SUM(CASE WHEN status='owned' THEN COALESCE(purchase_price, 0) ELSE 0 END) as total_invested,
            SUM(CASE WHEN status='owned' THEN COALESCE(market_price, purchase_price, 0) ELSE 0 END) as current_value,
            SUM(CASE WHEN status='sold' AND purchase_price IS NOT NULL THEN (sale_price - purchase_price) ELSE 0 END) as total_profit
        FROM cards {where}
    ''', params)
    row = c.fetchone()
    conn.close()
    return dict(row) if row else {}

def get_all_cards(status=None, search=None, sport=None, year=None, set_name=None, user_id=None, graded=None, sort=None, min_price=None, max_price=None):
    conn = get_db()
    c = conn.cursor()
    query = 'SELECT * FROM cards WHERE 1=1'
    params = []
    if user_id:
        query += ' AND user_id = ?'
        params.append(user_id)
    if status:
        query += ' AND status = ?'
        params.append(status)
    if search:
        query += ' AND (player LIKE ? OR set_name LIKE ? OR team LIKE ? OR variant LIKE ?)'
        like = f'%{search}%'
        params.extend([like, like, like, like])
    if sport:
        query += ' AND sport = ?'
        params.append(sport)
    if year:
        query += ' AND year = ?'
        params.append(int(year))
    if set_name:
        query += ' AND set_name = ?'
        params.append(set_name)
    if graded is not None:
        query += ' AND graded = ?'
        params.append(int(graded))
    if min_price is not None:
        query += ' AND purchase_price >= ?'
        params.append(float(min_price))
    if max_price is not None:
        query += ' AND purchase_price <= ?'
        params.append(float(max_price))
    sort_map = {
        'recent': 'created_at DESC',
        'price_asc': 'purchase_price ASC',
        'price_desc': 'purchase_price DESC',
        'market_desc': 'market_price DESC',
        'profit_desc': '(COALESCE(sale_price, market_price, 0) - COALESCE(purchase_price, 0)) DESC',
        'player': 'player ASC',
    }
    query += ' ORDER BY ' + sort_map.get(sort, 'created_at DESC')
    c.execute(query, params)
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_filter_options(user_id=None):
    conn = get_db()
    c = conn.cursor()
    if user_id:
        c.execute('SELECT DISTINCT sport FROM cards WHERE user_id=? AND sport IS NOT NULL ORDER BY sport', (user_id,))
        sports = [r[0] for r in c.fetchall()]
        c.execute('SELECT DISTINCT year FROM cards WHERE user_id=? AND year IS NOT NULL ORDER BY year DESC', (user_id,))
        years = [r[0] for r in c.fetchall()]
        c.execute('SELECT DISTINCT set_name FROM cards WHERE user_id=? AND set_name IS NOT NULL ORDER BY set_name', (user_id,))
        sets = [r[0] for r in c.fetchall()]
    else:
        c.execute('SELECT DISTINCT sport FROM cards WHERE sport IS NOT NULL ORDER BY sport')
        sports = [r[0] for r in c.fetchall()]
        c.execute('SELECT DISTINCT year FROM cards WHERE year IS NOT NULL ORDER BY year DESC')
        years = [r[0] for r in c.fetchall()]
        c.execute('SELECT DISTINCT set_name FROM cards WHERE set_name IS NOT NULL ORDER BY set_name')
        sets = [r[0] for r in c.fetchall()]
    conn.close()
    return {'sports': sports, 'years': years, 'sets': sets}

def get_card(card_id, user_id=None):
    conn = get_db()
    c = conn.cursor()
    if user_id:
        c.execute('SELECT * FROM cards WHERE id = ? AND user_id = ?', (card_id, user_id))
    else:
        c.execute('SELECT * FROM cards WHERE id = ?', (card_id,))
    row = c.fetchone()
    conn.close()
    return dict(row) if row else None

def create_card(data, user_id=1):
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        INSERT INTO cards
        (user_id, player, year, sport, team, set_name, variant, card_number, numbering,
         graded, grading_company, grade, photo_front, photo_back,
         purchase_price, purchase_date, market_price, market_price_updated, notes, gemini_raw,
         personal_collection)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    ''', (
        user_id,
        data.get('player'), data.get('year'), data.get('sport'), data.get('team'),
        data.get('set_name'), data.get('variant'), data.get('card_number'),
        data.get('numbering'), data.get('graded', 0), data.get('grading_company'),
        data.get('grade'), data.get('photo_front'), data.get('photo_back'),
        data.get('purchase_price'), data.get('purchase_date'),
        data.get('market_price'), data.get('market_price_updated'),
        data.get('notes'), data.get('gemini_raw'),
        1 if data.get('personal_collection') else 0
    ))
    card_id = c.lastrowid
    conn.commit()
    conn.close()
    return card_id

def update_card(card_id, data):
    conn = get_db()
    c = conn.cursor()
    fields = []
    params = []
    allowed = ['player','year','sport','team','set_name','variant','card_number',
               'numbering','graded','grading_company','grade','purchase_price',
               'purchase_date','sale_price','sale_date','status','market_price',
               'market_price_updated','qr_code','notes','personal_collection',
               'traded_in_trade_id','cert_number']
    for field in allowed:
        if field in data:
            fields.append(f'{field} = ?')
            params.append(data[field])
    if not fields:
        return
    params.append(card_id)
    c.execute(f'UPDATE cards SET {", ".join(fields)} WHERE id = ?', params)
    conn.commit()
    conn.close()

def delete_card(card_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM price_history WHERE card_id = ?', (card_id,))
    c.execute('DELETE FROM cards WHERE id = ?', (card_id,))
    conn.commit()
    conn.close()

def add_price_history(card_id, price, source):
    conn = get_db()
    c = conn.cursor()
    c.execute('INSERT INTO price_history (card_id, price, source) VALUES (?,?,?)',
              (card_id, price, source))
    conn.commit()
    conn.close()

def get_price_history(card_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM price_history WHERE card_id = ? ORDER BY recorded_at DESC LIMIT 20',
              (card_id,))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_stats_by_sport(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'AND user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    c.execute(f'''
        SELECT sport,
            COUNT(*) as total,
            SUM(CASE WHEN status='owned' THEN 1 ELSE 0 END) as owned,
            SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END) as sold,
            SUM(COALESCE(purchase_price, 0)) as invested
        FROM cards WHERE sport IS NOT NULL {where}
        GROUP BY sport ORDER BY total DESC
    ''', params)
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_top_cards(user_id=None, limit=5):
    conn = get_db()
    c = conn.cursor()
    where = 'AND user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    c.execute(f'''
        SELECT *, (COALESCE(market_price, purchase_price, 0) - COALESCE(purchase_price, 0)) as gain
        FROM cards WHERE status='owned' AND purchase_price IS NOT NULL {where}
        ORDER BY gain DESC LIMIT ?
    ''', (*params, limit))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_stats_by_player(user_id=None, limit=20):
    conn = get_db()
    c = conn.cursor()
    where = 'WHERE user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    c.execute(f'''
        SELECT player,
               COUNT(*) as total,
               SUM(CASE WHEN status='owned' THEN 1 ELSE 0 END) as owned,
               SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END) as sold,
               SUM(COALESCE(purchase_price, 0)) as total_invested,
               SUM(CASE WHEN status='sold' THEN COALESCE(sale_price,0) - COALESCE(purchase_price,0) ELSE 0 END) as profit
        FROM cards {where}
        GROUP BY player
        ORDER BY total DESC
        LIMIT ?
    ''', (*params, limit))
    rows = c.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_alerts(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'AND user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    # Cartas owned más de 6 meses sin vender, excluyendo colección personal
    c.execute(f'''
        SELECT COUNT(*) as count FROM cards
        WHERE status='owned'
        AND personal_collection = 0
        AND purchase_date IS NOT NULL
        AND purchase_date <= date('now', '-6 months')
        {where}
    ''', params)
    old_cards = c.fetchone()['count']

    c.execute(f'''
        SELECT id, player, purchase_date FROM cards
        WHERE status='owned'
        AND personal_collection = 0
        AND purchase_date IS NOT NULL
        AND purchase_date <= date('now', '-6 months')
        {where}
        ORDER BY purchase_date ASC
        LIMIT 10
    ''', params)
    old_cards_list = [dict(r) for r in c.fetchall()]
    conn.close()
    return {'old_cards_count': old_cards, 'old_cards': old_cards_list}

def get_profit_by_period(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'AND user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()

    def query(period_filter):
        c.execute(f'''
            SELECT
                COUNT(*) as sold_count,
                COALESCE(SUM(sale_price - COALESCE(purchase_price, 0)), 0) as profit
            FROM cards
            WHERE status='sold' AND sale_date IS NOT NULL
            AND sale_date >= {period_filter}
            {where}
        ''', params)
        return dict(c.fetchone())

    result = {
        'today':   query("date('now')"),
        'week':    query("date('now', '-7 days')"),
        'month':   query("date('now', '-30 days')"),
        'quarter': query("date('now', '-90 days')"),
        'year':    query("date('now', '-365 days')"),
        'all':     query("'1900-01-01'"),
    }

    # Beneficio por mes (últimos 12 meses)
    c.execute(f'''
        SELECT
            strftime('%Y-%m', sale_date) as month,
            COUNT(*) as sold_count,
            COALESCE(SUM(sale_price - COALESCE(purchase_price, 0)), 0) as profit
        FROM cards
        WHERE status='sold' AND sale_date IS NOT NULL
        AND sale_date >= date('now', '-12 months')
        {where}
        GROUP BY month ORDER BY month ASC
    ''', params)
    result['by_month'] = [dict(r) for r in c.fetchall()]

    conn.close()
    return result

# --- Producto Sellado ---

def init_sealed_table():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS sealed_products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            name TEXT NOT NULL,
            sport TEXT,
            year INTEGER,
            brand TEXT,
            product_type TEXT DEFAULT 'hobby_box',
            quantity INTEGER DEFAULT 1,
            purchase_price REAL,
            purchase_date TEXT,
            sale_price REAL,
            sale_date TEXT,
            market_price REAL,
            status TEXT DEFAULT 'sealed',
            photo TEXT,
            notes TEXT,
            quantity_sold INTEGER DEFAULT 0,
            quantity_traded INTEGER DEFAULT 0,
            traded_in_trade_id INTEGER,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    # Migraciones: añadir columnas que falten en bases de datos antiguas
    for sql in [
        'ALTER TABLE sealed_products ADD COLUMN quantity_sold INTEGER DEFAULT 0',
        'ALTER TABLE sealed_products ADD COLUMN quantity_traded INTEGER DEFAULT 0',
        'ALTER TABLE sealed_products ADD COLUMN traded_in_trade_id INTEGER',
    ]:
        try:
            conn.execute(sql)
            conn.commit()
        except Exception:
            pass
    conn.commit()
    conn.close()

def _con_disponibles(item):
    """Añade cuántas unidades quedan: total menos vendidas menos trasteadas."""
    if not item:
        return item
    total = item.get('quantity') or 1
    item['quantity_available'] = max(
        0, total - (item.get('quantity_sold') or 0) - (item.get('quantity_traded') or 0))
    return item


def get_all_sealed(user_id=None, status=None):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    query = 'SELECT * FROM sealed_products WHERE 1=1'
    params = []
    if user_id:
        query += ' AND user_id = ?'
        params.append(user_id)
    if status:
        query += ' AND status = ?'
        params.append(status)
    query += ' ORDER BY created_at DESC'
    c.execute(query, params)
    rows = c.fetchall()
    conn.close()
    return [_con_disponibles(dict(r)) for r in rows]

def get_sealed(sealed_id, user_id=None):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    if user_id:
        c.execute('SELECT * FROM sealed_products WHERE id=? AND user_id=?', (sealed_id, user_id))
    else:
        c.execute('SELECT * FROM sealed_products WHERE id=?', (sealed_id,))
    row = c.fetchone()
    conn.close()
    return _con_disponibles(dict(row)) if row else None

def create_sealed(data, user_id=1):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        INSERT INTO sealed_products
        (user_id, name, sport, year, brand, product_type, quantity,
         purchase_price, purchase_date, market_price, status, photo, notes)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
    ''', (
        user_id, data.get('name'), data.get('sport'), data.get('year'),
        data.get('brand'), data.get('product_type', 'hobby_box'),
        int(data.get('quantity') or 1),
        data.get('purchase_price'), data.get('purchase_date'),
        data.get('market_price'), data.get('status', 'sealed'),
        data.get('photo'), data.get('notes')
    ))
    new_id = c.lastrowid
    conn.commit()
    conn.close()
    return new_id

def update_sealed(sealed_id, data):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    allowed = ['name','sport','year','brand','product_type','quantity',
               'purchase_price','purchase_date','sale_price','sale_date',
               'market_price','status','photo','notes']
    fields = []
    params = []
    for field in allowed:
        if field in data:
            fields.append(f'{field} = ?')
            params.append(data[field])
    if not fields:
        return
    params.append(sealed_id)
    c.execute(f'UPDATE sealed_products SET {", ".join(fields)} WHERE id = ?', params)
    conn.commit()
    conn.close()

def sell_sealed_unit(sealed_id, sale_price, sale_date=None):
    """Registra la venta de una unidad. Devuelve el item actualizado o None si no hay stock."""
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT quantity, quantity_sold, quantity_traded FROM sealed_products WHERE id=?',
              (sealed_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return None
    qty = row['quantity'] or 1
    qty_sold = row['quantity_sold'] or 0
    qty_traded = row['quantity_traded'] or 0
    if qty_sold + qty_traded >= qty:
        conn.close()
        return None  # ya no queda stock
    new_sold = qty_sold + 1
    new_status = 'sold' if new_sold + qty_traded >= qty else 'opened'
    c.execute('''UPDATE sealed_products
                 SET quantity_sold=?, sale_price=?, sale_date=?, status=?
                 WHERE id=?''',
              (new_sold, float(sale_price), sale_date, new_status, sealed_id))
    conn.commit()
    c.execute('SELECT * FROM sealed_products WHERE id=?', (sealed_id,))
    updated = c.fetchone()
    conn.close()
    return dict(updated) if updated else None

def delete_sealed(sealed_id):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM sealed_products WHERE id = ?', (sealed_id,))
    conn.commit()
    conn.close()

def get_sealed_stats(user_id=None):
    init_sealed_table()
    conn = get_db()
    c = conn.cursor()
    where = 'WHERE user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    and_or = 'AND' if user_id else 'WHERE'
    c.execute(f'''
        SELECT
            COUNT(*) as total,
            SUM(COALESCE(quantity,1) - COALESCE(quantity_sold,0) - COALESCE(quantity_traded,0)) as sealed_count,
            SUM(COALESCE(quantity_sold,0)) as sold_count,
            SUM(COALESCE(quantity_traded,0)) as traded_count,
            SUM(COALESCE(purchase_price,0) * COALESCE(quantity,1)) as total_invested,
            SUM(COALESCE(market_price, purchase_price, 0) * (COALESCE(quantity,1) - COALESCE(quantity_sold,0) - COALESCE(quantity_traded,0))) as current_value,
            SUM((COALESCE(sale_price,0) - COALESCE(purchase_price,0)) * COALESCE(quantity_sold,0)) as profit
        FROM sealed_products {where}
    ''', params)
    row = c.fetchone()
    conn.close()
    return dict(row) if row else {}

# --- Trades ---

def _trade_sealed_unit(c, sealed_id, trade_id):
    """Da salida a una unidad de material sellado por un trade.
    Devuelve True si había stock disponible."""
    c.execute('SELECT quantity, quantity_sold, quantity_traded FROM sealed_products WHERE id=?',
              (sealed_id,))
    row = c.fetchone()
    if not row:
        return False
    qty = row['quantity'] or 1
    fuera = (row['quantity_sold'] or 0) + (row['quantity_traded'] or 0)
    if fuera >= qty:
        return False  # ya no queda stock
    nuevas_trade = (row['quantity_traded'] or 0) + 1
    quedan = qty - (row['quantity_sold'] or 0) - nuevas_trade
    nuevo_estado = 'traded' if quedan <= 0 else 'sealed'
    c.execute('''UPDATE sealed_products
                 SET quantity_traded=?, status=?, traded_in_trade_id=?
                 WHERE id=?''',
              (nuevas_trade, nuevo_estado, trade_id, sealed_id))
    return True


def _insert_trade_item(c, trade_id, item, direction, assigned_cost=None):
    """Inserta una línea del trade. Acepta cartas (card_id) y sellado (sealed_id)."""
    sealed_id = item.get('sealed_id')
    card_id = item.get('card_id')
    item_type = item.get('item_type') or ('sealed' if sealed_id else 'card')
    c.execute('''
        INSERT INTO trade_cards
            (trade_id, card_id, sealed_id, item_type, direction, player, description,
             value, assigned_cost)
        VALUES (?,?,?,?,?,?,?,?,?)
    ''', (trade_id, card_id, sealed_id, item_type, direction,
          item.get('player'), item.get('description'), item.get('value'), assigned_cost))
    return card_id, sealed_id, item_type


def _reparte_coste(entregado, recibidos):
    """Reparte el coste de lo entregado entre lo recibido.
    En proporción al valor de cada pieza; a partes iguales si no hay valores."""
    if not recibidos:
        return []
    base = sum(float(r.get('value') or 0) for r in recibidos)
    if base > 0:
        costes = [entregado * (float(r.get('value') or 0) / base) for r in recibidos]
    else:
        costes = [entregado / len(recibidos)] * len(recibidos)
    costes = [round(x, 2) for x in costes]
    # El redondeo se ajusta en la última pieza para que la suma cuadre al céntimo
    desfase = round(entregado - sum(costes), 2)
    if costes and desfase:
        costes[-1] = round(costes[-1] + desfase, 2)
    return costes


def _alta_recibido(c, item, coste, trade_id, trade_date, user_id):
    """Da de alta en el inventario una pieza recibida que aún no existe.

    Conserva lo que haya salido de la foto (deporte, equipo, numeración,
    graduación, fotos), de modo que la carta nace completa y no hay que
    rellenarla después a mano."""
    if (item.get('item_type') or 'card') == 'sealed':
        c.execute("""
            INSERT INTO sealed_products
                (user_id, name, sport, year, brand, product_type, quantity,
                 purchase_price, purchase_date, market_price, status, photo, notes)
            VALUES (?,?,?,?,?,?,1,?,?,?, 'sealed', ?, ?)
        """, (user_id, item.get('player'), item.get('sport'), item.get('year'),
              item.get('description'), item.get('product_type') or 'other',
              coste, trade_date, item.get('value'), item.get('photo'),
              'Recibido en trade #%d' % trade_id))
        return 'sealed', c.lastrowid

    c.execute("""
        INSERT INTO cards
            (user_id, player, year, sport, team, set_name, variant, card_number,
             numbering, graded, grading_company, grade, photo_front, photo_back,
             purchase_price, purchase_date, market_price, status, notes, traded_in_trade_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'owned', ?, ?)
    """, (user_id, item.get('player'), item.get('year'), item.get('sport'),
          item.get('team'), item.get('description'), item.get('variant'),
          item.get('card_number'), item.get('numbering'),
          1 if item.get('graded') else 0, item.get('grading_company'), item.get('grade'),
          item.get('photo_front'), item.get('photo_back'),
          coste, trade_date, item.get('value'),
          'Recibido en trade #%d' % trade_id, trade_id))
    return 'card', c.lastrowid


def create_trade(data, user_id=1):
    conn = get_db()
    c = conn.cursor()
    trade_date = data.get('trade_date')
    c.execute('''
        INSERT INTO trades (user_id, trade_date, notes, counterpart)
        VALUES (?, ?, ?, ?)
    ''', (user_id, trade_date, data.get('notes'), data.get('counterpart')))
    trade_id = c.lastrowid

    # Lo que entrego sale de mi inventario
    entregado = 0.0
    for item in data.get('give', []):
        card_id, sealed_id, item_type = _insert_trade_item(c, trade_id, item, 'give')
        entregado += float(item.get('value') or 0)
        if item_type == 'sealed' and sealed_id:
            _trade_sealed_unit(c, sealed_id, trade_id)
        elif card_id:
            c.execute("UPDATE cards SET status='traded', traded_in_trade_id=? WHERE id=?",
                      (trade_id, card_id))

    # Lo que recibo hereda como precio de compra el coste de lo entregado,
    # repartido en proporción a su valor
    recibidos = data.get('receive', [])
    costes = _reparte_coste(entregado, recibidos)
    for item, coste in zip(recibidos, costes):
        item_type = item.get('item_type') or ('sealed' if item.get('sealed_id') else 'card')
        card_id = item.get('card_id')
        sealed_id = item.get('sealed_id')

        if not card_id and not sealed_id:
            # Pieza nueva: entra en el inventario con ese coste
            kind, new_id = _alta_recibido(c, item, coste, trade_id, trade_date, user_id)
            if kind == 'sealed':
                item = {**item, 'sealed_id': new_id, 'item_type': 'sealed'}
            else:
                item = {**item, 'card_id': new_id, 'item_type': 'card'}
        elif item_type == 'sealed' and sealed_id:
            c.execute('''UPDATE sealed_products
                         SET purchase_price=?, purchase_date=COALESCE(purchase_date, ?)
                         WHERE id=?''', (coste, trade_date, sealed_id))
        elif card_id:
            c.execute('''UPDATE cards
                         SET purchase_price=?, purchase_date=COALESCE(purchase_date, ?),
                             status='owned'
                         WHERE id=?''', (coste, trade_date, card_id))

        _insert_trade_item(c, trade_id, item, 'receive', assigned_cost=coste)

    conn.commit()
    conn.close()
    return trade_id

def get_trades(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'WHERE t.user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()
    c.execute(f'''
        SELECT t.*,
            (SELECT COALESCE(SUM(tc.value),0) FROM trade_cards tc WHERE tc.trade_id=t.id AND tc.direction='give') as give_value,
            (SELECT COALESCE(SUM(tc.value),0) FROM trade_cards tc WHERE tc.trade_id=t.id AND tc.direction='receive') as receive_value
        FROM trades t {where}
        ORDER BY t.trade_date DESC, t.created_at DESC
    ''', params)
    trades = [dict(r) for r in c.fetchall()]
    for trade in trades:
        c.execute("SELECT * FROM trade_cards WHERE trade_id=?", (trade['id'],))
        trade['cards'] = [dict(r) for r in c.fetchall()]
    conn.close()
    return trades

def get_trade(trade_id, user_id=None):
    conn = get_db()
    c = conn.cursor()
    if user_id:
        c.execute('SELECT * FROM trades WHERE id=? AND user_id=?', (trade_id, user_id))
    else:
        c.execute('SELECT * FROM trades WHERE id=?', (trade_id,))
    trade = c.fetchone()
    if not trade:
        conn.close()
        return None
    trade = dict(trade)
    c.execute("SELECT * FROM trade_cards WHERE trade_id=?", (trade_id,))
    trade['cards'] = [dict(r) for r in c.fetchall()]
    conn.close()
    return trade


def get_portfolio_summary(user_id=None):
    conn = get_db()
    c = conn.cursor()
    where = 'WHERE user_id = ?' if user_id else ''
    params = (user_id,) if user_id else ()

    c.execute(f'''
        SELECT
            COUNT(*) as total_cards,
            SUM(CASE WHEN status='owned' THEN 1 ELSE 0 END) as owned,
            SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END) as sold,
            SUM(CASE WHEN graded=1 AND status='owned' THEN 1 ELSE 0 END) as graded_owned,
            SUM(CASE WHEN status='owned' THEN COALESCE(purchase_price,0) ELSE 0 END) as total_cost,
            SUM(CASE WHEN status='owned' THEN COALESCE(market_price, purchase_price, 0) ELSE 0 END) as current_value,
            SUM(CASE WHEN status='sold' THEN COALESCE(sale_price,0) - COALESCE(purchase_price,0) ELSE 0 END) as realized_profit,
            SUM(CASE WHEN status='owned' AND market_price IS NOT NULL THEN market_price - COALESCE(purchase_price,0) ELSE 0 END) as unrealized_gain,
            COUNT(CASE WHEN status='owned' AND market_price IS NOT NULL THEN 1 END) as cards_with_price
        FROM cards {where}
    ''', params)
    summary = dict(c.fetchone())

    # Top 5 cartas por valor de mercado
    c.execute(f'''
        SELECT id, player, year, set_name, grading_company, grade,
               purchase_price, market_price, photo_front,
               COALESCE(market_price, purchase_price, 0) as value,
               COALESCE(market_price, purchase_price, 0) - COALESCE(purchase_price, 0) as gain
        FROM cards WHERE status='owned' {'AND user_id=?' if user_id else ''}
        ORDER BY value DESC LIMIT 5
    ''', params)
    summary['top_by_value'] = [dict(r) for r in c.fetchall()]

    # Top 5 por ganancia latente
    c.execute(f'''
        SELECT id, player, year, set_name, grading_company, grade,
               purchase_price, market_price, photo_front,
               market_price - COALESCE(purchase_price, 0) as gain
        FROM cards WHERE status='owned' AND market_price IS NOT NULL AND purchase_price IS NOT NULL
        {'AND user_id=?' if user_id else ''}
        ORDER BY gain DESC LIMIT 5
    ''', params)
    summary['top_by_gain'] = [dict(r) for r in c.fetchall()]

    # Distribución por deporte
    c.execute(f'''
        SELECT sport, COUNT(*) as n,
               SUM(COALESCE(market_price, purchase_price, 0)) as value
        FROM cards WHERE status='owned' AND sport IS NOT NULL {('AND user_id=?' if user_id else '')}
        GROUP BY sport ORDER BY n DESC
    ''', params)
    summary['by_sport'] = [dict(r) for r in c.fetchall()]

    # Valor mensual acumulado en ventas (últimos 12 meses)
    c.execute(f'''
        SELECT strftime('%Y-%m', sale_date) as month,
               SUM(sale_price) as revenue,
               SUM(sale_price - COALESCE(purchase_price,0)) as profit,
               COUNT(*) as sold
        FROM cards WHERE status='sold' AND sale_date IS NOT NULL
        AND sale_date >= date('now', '-12 months')
        {('AND user_id=?' if user_id else '')}
        GROUP BY month ORDER BY month ASC
    ''', params)
    summary['monthly_sales'] = [dict(r) for r in c.fetchall()]

    conn.close()
    return summary
