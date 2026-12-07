import os
import uuid
from flask import Flask, render_template, request, jsonify, send_file, send_from_directory, session, redirect, url_for
from flask_cors import CORS
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta
from functools import wraps

load_dotenv()

from database import (init_db as _init_db, get_stats, get_all_cards, get_card, create_card, update_card,
                      add_price_history, get_price_history, get_filter_options,
                      create_user, verify_user, get_user, get_all_users,
                      get_stats_by_sport, get_top_cards, get_stats_by_player,
                      get_alerts, get_profit_by_period,
                      create_trade, get_trades, get_trade,
                      get_portfolio_summary,
                      get_all_sealed, get_sealed, create_sealed, update_sealed,
                      delete_sealed, get_sealed_stats)
from gemini_service import identify_card, identify_sealed
from database import sell_sealed_unit as db_sell_sealed_unit
from ebay_service import search_card_price, get_recent_sales
from qr_service import generate_qr
from excel_service import export_collection

app = Flask(__name__)
CORS(app)
app.secret_key = os.getenv('SECRET_KEY', 'sportcards-2024')
app.permanent_session_lifetime = timedelta(days=365)

# Inicializar BD siempre (tambi&#233;n con gunicorn en producci&#243;n)
_init_db()

DATA_DIR = os.getenv('DATA_DIR', os.path.dirname(__file__))
UPLOAD_DIR = os.path.join(DATA_DIR, 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp', 'heic', 'heif'}

def allowed_file(filename, content_type=None):
    if content_type and content_type.startswith('image/'):
        return True
    if not filename or '.' not in filename:
        return bool(content_type and content_type.startswith('image/'))
    return filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login_page'))
        return f(*args, **kwargs)
    return decorated

def current_user_id():
    return session.get('user_id', 1)

def save_photo(file, subfolder):
    import io
    from PIL import Image, ImageOps
    dest_dir = os.path.join(UPLOAD_DIR, subfolder)
    os.makedirs(dest_dir, exist_ok=True)
    filename = f'{uuid.uuid4().hex}.jpg'
    path = os.path.join(dest_dir, filename)
    raw = file.read()
    img = Image.open(io.BytesIO(raw))
    img.load()
    img = ImageOps.exif_transpose(img)
    img = img.convert('RGB')
    img.thumbnail((1200, 1200), Image.LANCZOS)
    img.save(path, 'JPEG', quality=75, optimize=True, exif=b'')
    return path, f'uploads/{subfolder}/{filename}'

# --- P&#225;ginas ---

@app.route('/login', methods=['GET'])
def login_page():
    if 'user_id' in session:
        return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/login', methods=['POST'])
def do_login():
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    if not username or not password:
        return jsonify({'error': 'Usuario y contrase&#241;a requeridos'}), 400
    user = verify_user(username, password)
    if not user:
        return jsonify({'error': 'Usuario o contrase&#241;a incorrectos'}), 401
    session.permanent = True
    session['user_id'] = user['id']
    session['username'] = user['username']
    return jsonify({'ok': True, 'username': user['username']})

@app.route('/register', methods=['POST'])
def do_register():
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    if not username or not password:
        return jsonify({'error': 'Usuario y contrase&#241;a requeridos'}), 400
    if len(password) < 4:
        return jsonify({'error': 'La contrase&#241;a debe tener al menos 4 caracteres'}), 400
    user_id, error = create_user(username, password)
    if error:
        return jsonify({'error': error}), 400
    session.permanent = True
    session['user_id'] = user_id
    session['username'] = username.lower()
    return jsonify({'ok': True, 'username': username.lower()})

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login_page'))

@app.route('/')
@login_required
def index():
    return render_template('index.html', username=session.get('username'))

@app.route('/add')
@login_required
def add_page():
    return render_template('add_card.html')

@app.route('/collection')
@login_required
def collection_page():
    return render_template('collection.html')

@app.route('/card/<int:card_id>')
@login_required
def card_detail(card_id):
    return render_template('card_detail.html', card_id=card_id)

@app.route('/stats')
@login_required
def stats_page():
    return render_template('stats.html', username=session.get('username'))

@app.route('/sealed')
@login_required
def sealed_page():
    return render_template('sealed.html')

@app.route('/sealed/add', methods=['GET', 'POST'])
@login_required
def add_sealed_page():
    if request.method == 'POST':
        data = request.form.to_dict()
        photo_identified = data.pop('photo_identified', None)
        photo_file = request.files.get('photo')
        if photo_identified:
            data['photo'] = photo_identified
        elif photo_file and photo_file.filename and allowed_file(photo_file.filename, photo_file.content_type):
            _, photo_rel = save_photo(photo_file, 'sealed')
            data['photo'] = photo_rel
        if data.get('purchase_price'):
            data['purchase_price'] = float(data['purchase_price'])
        if data.get('market_price'):
            data['market_price'] = float(data['market_price'])
        if data.get('sale_price'):
            data['sale_price'] = float(data['sale_price'])
        if data.get('year'):
            data['year'] = int(data['year'])
        new_id = create_sealed(data, user_id=current_user_id())
        return redirect(f'/sealed/{new_id}')
    return render_template('add_sealed.html')

@app.route('/sealed/<int:sealed_id>')
@login_required
def sealed_detail_page(sealed_id):
    item = get_sealed(sealed_id, user_id=current_user_id())
    if not item:
        return redirect('/sealed')
    return render_template('sealed_detail.html', item=item)

@app.route('/sealed/<int:sealed_id>/edit', methods=['POST'])
@login_required
def edit_sealed(sealed_id):
    data = request.form.to_dict()
    photo_file = request.files.get('photo')
    if photo_file and photo_file.filename and allowed_file(photo_file.filename, photo_file.content_type):
        data['photo'] = save_photo(photo_file, 'sealed')
    for f in ['purchase_price', 'sale_price', 'market_price']:
        if data.get(f):
            data[f] = float(data[f])
        elif f in data:
            data[f] = None
    if data.get('year'):
        data['year'] = int(data['year'])
    update_sealed(sealed_id, data)
    return redirect(f'/sealed/{sealed_id}')

@app.route('/sealed/<int:sealed_id>/sell-unit', methods=['POST'])
@login_required
def sell_sealed_unit_route(sealed_id):
    sale_price = request.form.get('sale_price')
    sale_date  = request.form.get('sale_date') or None
    if not sale_price:
        return redirect(f'/sealed/{sealed_id}')
    db_sell_sealed_unit(sealed_id, float(sale_price), sale_date)
    return redirect(f'/sealed/{sealed_id}')

@app.route('/sealed/<int:sealed_id>/delete', methods=['POST'])
@login_required
def delete_sealed_item(sealed_id):
    delete_sealed(sealed_id)
    return redirect('/sealed')

@app.route('/api/sealed')
@login_required
def api_sealed():
    status = request.args.get('status')
    items = get_all_sealed(user_id=current_user_id(), status=status or None)
    return jsonify(items)

@app.route('/api/sealed/stats')
@login_required
def api_sealed_stats():
    return jsonify(get_sealed_stats(user_id=current_user_id()))

@app.route('/api/identify-sealed', methods=['POST'])
@login_required
def api_identify_sealed():
    photo_file = request.files.get('photo')
    if not photo_file:
        return jsonify({'error': 'Foto requerida'}), 400
    try:
        photo_path, photo_rel = save_photo(photo_file, 'sealed')
    except Exception as e:
        return jsonify({'error': f'Error procesando foto: {str(e)}'}), 400
    data, error = identify_sealed(photo_path)
    if error:
        return jsonify({'error': error}), 500
    data['photo'] = photo_rel
    return jsonify(data)

@app.route('/trades')
@login_required
def trades_page():
    return render_template('trades.html')

@app.route('/user/<username>')
@login_required
def user_collection(username):
    from database import get_user_by_username
    target = get_user_by_username(username)
    if not target:
        return 'Usuario no encontrado', 404
    if target['id'] == session.get('user_id'):
        return redirect(url_for('collection_page'))
    return render_template('collection_readonly.html',
                           target_username=target['username'],
                           viewer_username=session.get('username'))

# --- API ---

@app.route('/api/users')
@login_required
def api_users():
    users = get_all_users()
    me = session.get('user_id')
    return jsonify([u for u in users if u['id'] != me])

@app.route('/api/user/<username>/cards')
@login_required
def api_user_cards(username):
    from database import get_user_by_username
    target = get_user_by_username(username)
    if not target:
        return jsonify({'error': 'Usuario no encontrado'}), 404
    status = request.args.get('status')
    search = request.args.get('q')
    sport = request.args.get('sport')
    year = request.args.get('year')
    set_name = request.args.get('set')
    cards = get_all_cards(status=status, search=search, sport=sport, year=year,
                          set_name=set_name, user_id=target['id'])
    return jsonify(cards)

@app.route('/api/user/<username>/filter-options')
@login_required
def api_user_filter_options(username):
    from database import get_user_by_username
    target = get_user_by_username(username)
    if not target:
        return jsonify({'error': 'Usuario no encontrado'}), 404
    return jsonify(get_filter_options(user_id=target['id']))

@app.route('/api/stats')
@login_required
def api_stats():
    return jsonify(get_stats(user_id=current_user_id()))

@app.route('/api/stats/detail')
@login_required
def api_stats_detail():
    uid = current_user_id()
    return jsonify({
        'by_sport': get_stats_by_sport(user_id=uid),
        'top_cards': get_top_cards(user_id=uid),
        'by_player': get_stats_by_player(user_id=uid),
        'general': get_stats(user_id=uid)
    })

@app.route('/api/alerts')
@login_required
def api_alerts():
    return jsonify(get_alerts(user_id=current_user_id()))

@app.route('/api/profit/periods')
@login_required
def api_profit_periods():
    return jsonify(get_profit_by_period(user_id=current_user_id()))

@app.route('/api/trades', methods=['GET'])
@login_required
def api_trades():
    return jsonify(get_trades(user_id=current_user_id()))

@app.route('/api/trades', methods=['POST'])
@login_required
def api_create_trade():
    data = request.get_json()
    trade_id = create_trade(data, user_id=current_user_id())
    return jsonify({'id': trade_id}), 201

@app.route('/api/trade/<int:trade_id>', methods=['GET'])
@login_required
def api_trade(trade_id):
    trade = get_trade(trade_id, user_id=current_user_id())
    if not trade:
        return jsonify({'error': 'Trade no encontrado'}), 404
    return jsonify(trade)

@app.route('/api/cards')
@login_required
def api_cards():
    status = request.args.get('status')
    search = request.args.get('q')
    sport = request.args.get('sport')
    year = request.args.get('year')
    set_name = request.args.get('set')
    graded = request.args.get('graded')
    sort = request.args.get('sort')
    min_price = request.args.get('min_price')
    max_price = request.args.get('max_price')
    cards = get_all_cards(status=status, search=search, sport=sport, year=year, set_name=set_name,
                          user_id=current_user_id(), graded=graded, sort=sort,
                          min_price=min_price, max_price=max_price)
    return jsonify(cards)

@app.route('/api/filter-options')
@login_required
def api_filter_options():
    return jsonify(get_filter_options(user_id=current_user_id()))

@app.route('/api/card/<int:card_id>')
@login_required
def api_card(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'Carta no encontrada'}), 404
    card['price_history'] = get_price_history(card_id)
    return jsonify(card)

@app.route('/api/identify', methods=['POST'])
@login_required
def api_identify():
    front_file = request.files.get('front')
    back_file = request.files.get('back')

    if not front_file:
        return jsonify({'error': 'Foto delantera requerida'}), 400

    try:
        front_path, front_rel = save_photo(front_file, 'fronts')
    except Exception as e:
        return jsonify({'error': f'Error procesando foto delantera: {str(e)} (filename={front_file.filename}, ct={front_file.content_type})'}), 400
    back_path = None
    back_rel = None
    if back_file:
        try:
            back_path, back_rel = save_photo(back_file, 'backs')
        except Exception:
            pass

    data, error = identify_card(front_path, back_path)
    if error:
        return jsonify({'error': error}), 500

    data['photo_front'] = front_rel
    data['photo_back'] = back_rel

    # Precio de eBay autom&#225;tico (si est&#225; configurado)
    if data.get('player') and data.get('sport') != 'pokemon':
        result, _ = search_card_price(
            data.get('player'), data.get('year'), data.get('set_name'),
            data.get('numbering'), None, None
        )
        if result:
            data['market_price'] = result['average']
            data['market_price_updated'] = result['updated']
            data['ebay_result'] = result

    return jsonify(data)

@app.route('/api/cards', methods=['POST'])
@login_required
def api_create_card():
    data = request.get_json()
    if not data or not data.get('player'):
        return jsonify({'error': 'El nombre del jugador es requerido'}), 400

    card_id = create_card(data, user_id=current_user_id())

    qr_path = generate_qr(card_id)
    update_card(card_id, {'qr_code': qr_path})

    if data.get('purchase_price'):
        add_price_history(card_id, data['purchase_price'], 'compra')
    if data.get('market_price'):
        add_price_history(card_id, data['market_price'], 'ebay')

    return jsonify({'id': card_id, 'qr_code': qr_path}), 201

@app.route('/api/card/<int:card_id>', methods=['PUT'])
@login_required
def api_update_card(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'No autorizado'}), 403
    data = request.get_json()
    update_card(card_id, data)
    if data.get('market_price'):
        add_price_history(card_id, data['market_price'], 'mercado')
    if data.get('sale_price'):
        add_price_history(card_id, data['sale_price'], 'venta')
    return jsonify({'ok': True})

@app.route('/api/card/<int:card_id>/photos', methods=['POST'])
@login_required
def api_update_photos(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'No autorizado'}), 403
    updates = {}
    front_file = request.files.get('front')
    back_file = request.files.get('back')
    if front_file:
        try:
            _, front_rel = save_photo(front_file, 'fronts')
            updates['photo_front'] = front_rel
        except Exception as e:
            return jsonify({'error': f'Error procesando foto delantera: {e}'}), 400
    if back_file:
        try:
            _, back_rel = save_photo(back_file, 'backs')
            updates['photo_back'] = back_rel
        except Exception as e:
            return jsonify({'error': f'Error procesando foto trasera: {e}'}), 400
    if updates:
        update_card(card_id, updates)
    return jsonify({'ok': True, **updates})

@app.route('/api/card/<int:card_id>/sell', methods=['POST'])
@login_required
def api_sell_card(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'No autorizado'}), 403
    data = request.get_json()
    sale_price = data.get('sale_price')
    if not sale_price:
        return jsonify({'error': 'Precio de venta requerido'}), 400
    update_card(card_id, {
        'sale_price': sale_price,
        'sale_date': data.get('sale_date', datetime.now().strftime('%Y-%m-%d')),
        'status': 'sold'
    })
    add_price_history(card_id, sale_price, 'venta')
    card = get_card(card_id)
    purchase = card.get('purchase_price') or 0
    profit = round(float(sale_price) - purchase, 2)
    roi = round((profit / purchase) * 100, 1) if purchase else 0
    return jsonify({'profit': profit, 'roi': roi})

@app.route('/api/card/<int:card_id>/unsell', methods=['POST'])
@login_required
def api_unsell_card(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'No autorizado'}), 403
    update_card(card_id, {'status': 'owned', 'sale_price': None, 'sale_date': None})
    return jsonify({'ok': True})

@app.route('/api/card/<int:card_id>', methods=['DELETE'])
@login_required
def api_delete_card(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'No autorizado'}), 403
    from database import delete_card
    delete_card(card_id)
    return jsonify({'ok': True})

@app.route('/api/card/<int:card_id>/market-price', methods=['POST'])
@login_required
def api_market_price(card_id):
    card = get_card(card_id, user_id=current_user_id())
    if not card:
        return jsonify({'error': 'Carta no encontrada'}), 404

    if card.get('sport') == 'pokemon':
        result, error = search_pokemon_price(card.get('player'), card.get('set_name'), card.get('card_number'))
    else:
        result, error = search_card_price(
            card.get('player'), card.get('year'), card.get('set_name'),
            card.get('numbering'), card.get('grading_company'), card.get('grade')
        )

    if error:
        return jsonify({'error': error}), 500

    update_card(card_id, {
        'market_price': result['average'],
        'market_price_updated': result['updated']
    })
    add_price_history(card_id, result['average'], 'mercado')
    return jsonify(result)

@app.route('/api/ebay-search', methods=['POST'])
@login_required
def api_ebay_search():
    data = request.get_json()
    result, error = search_card_price(
        data.get('player'), data.get('year'), data.get('set_name'),
        data.get('numbering'), None, None
    )
    if error:
        return jsonify({'error': error}), 500
    return jsonify(result)

@app.route('/api/ebay-recent-sales', methods=['POST'])
@login_required
def api_ebay_recent_sales():
    data = request.get_json()
    result, error = get_recent_sales(
        data.get('player'), data.get('year'), data.get('set_name'),
        data.get('numbering'), data.get('grading_company'), data.get('grade')
    )
    if error:
        return jsonify({'error': error}), 500
    return jsonify(result)

@app.route('/api/portfolio')
@login_required
def api_portfolio():
    return jsonify(get_portfolio_summary(user_id=current_user_id()))

@app.route('/api/export')
@login_required
def api_export():
    status = request.args.get('status')
    cards = get_all_cards(status=status, user_id=current_user_id())
    path, filename = export_collection(cards)
    return send_file(path, as_attachment=True, download_name=filename)

@app.route('/api/backup')
@login_required
def api_backup():
    """Descarga una copia de seguridad de toda la base de datos.

    Usa el backup propio de SQLite en vez de copiar el fichero: así la copia
    es coherente aunque alguien esté escribiendo en ese momento.
    Solo para el propietario: el fichero contiene los datos de todos los usuarios.
    """
    if current_user_id() != 1:
        return jsonify({'error': 'Solo el propietario puede descargar la copia de seguridad'}), 403
    import sqlite3, tempfile
    from database import DB_PATH
    destino = os.path.join(tempfile.gettempdir(), 'sportcards-backup.db')
    origen = sqlite3.connect(DB_PATH)
    copia = sqlite3.connect(destino)
    try:
        with copia:
            origen.backup(copia)
    finally:
        copia.close()
        origen.close()
    nombre = 'sportcards-%s.db' % datetime.now().strftime('%Y-%m-%d-%H%M')
    return send_file(destino, as_attachment=True, download_name=nombre,
                     mimetype='application/octet-stream')

@app.route('/api/export/pdf')
@login_required
def api_export_pdf():
    from pdf_service import export_pdf
    cards = get_all_cards(user_id=current_user_id())
    stats = get_portfolio_summary(user_id=current_user_id())
    path, filename = export_pdf(cards, stats)
    return send_file(path, as_attachment=True, download_name=filename, mimetype='application/pdf')

@app.route('/uploads/<path:filename>')
def serve_upload(filename):
    return send_from_directory(UPLOAD_DIR, filename)

@app.route('/qrcodes/<path:filename>')
def serve_qr(filename):
    from qr_service import QR_DIR
    return send_from_directory(QR_DIR, filename)

@app.route('/static/manifest.json')
def manifest():
    return send_from_directory('static', 'manifest.json')

@app.route('/sw.js')
def service_worker():
    return send_from_directory('static', 'sw.js')

@app.route('/admin/fix-rotations')
@login_required
def fix_rotations():
    from PIL import Image, ImageOps
    fixed = 0
    errors = 0
    for root, dirs, files in os.walk(UPLOAD_DIR):
        for fname in files:
            if not fname.lower().endswith(('.jpg', '.jpeg')):
                continue
            fpath = os.path.join(root, fname)
            try:
                img = Image.open(fpath)
                img2 = ImageOps.exif_transpose(img)
                if img2 != img:
                    img2.save(fpath, 'JPEG', quality=75, optimize=True)
                    fixed += 1
            except Exception:
                errors += 1
    return jsonify({'fixed': fixed, 'errors': errors})

def search_pokemon_price(name, set_name, card_number):
    """Busca precio en eBay para cartas Pok&#233;mon."""
    return search_card_price(name, None, set_name, None, None, None)

@app.route('/ebay/marketplace-deletion', methods=['GET', 'POST'])
def ebay_marketplace_deletion():
    # eBay sends a GET challenge first, then POST notifications
    if request.method == 'GET':
        challenge_code = request.args.get('challenge_code', '')
        endpoint_url = os.getenv('EBAY_NOTIFICATION_ENDPOINT', 'https://web-production-424bb.up.railway.app/ebay/marketplace-deletion')
        verification_token = os.getenv('EBAY_VERIFICATION_TOKEN', 'dc9d7286b9cf5e662bc61edb6bd2290c243d393c')
        import hashlib, json as _json
        hash_str = challenge_code + verification_token + endpoint_url
        challenge_response = hashlib.sha256(hash_str.encode()).hexdigest()
        return _json.dumps({'challengeResponse': challenge_response}), 200, {'Content-Type': 'application/json'}
    # POST: eBay notifies of account deletion &#8212; log and acknowledge
    return jsonify({'status': 'ok'}), 200

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5052, debug=True)
