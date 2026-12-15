import sqlite3
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, flash
from jinja2 import DictLoader

IVA = 0.16
STOCK_CRITICO = 10


# ───────────────────────── Base de datos ─────────────────────────
class BaseDatos:
    def __init__(self, nombre_db="comercio.db"):
        # check_same_thread=False: Flask atiende cada petición en un hilo distinto
        self.conn = sqlite3.connect(nombre_db, check_same_thread=False)
        self.crear_tablas()
        self.inicializar_datos()

    def crear_tablas(self):
        c = self.conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS productos (
                id TEXT PRIMARY KEY,
                nombre TEXT NOT NULL,
                categoria TEXT NOT NULL,
                precio REAL NOT NULL,
                stock INTEGER NOT NULL,
                fecha_vencimiento TEXT
            )""")
        c.execute("""
            CREATE TABLE IF NOT EXISTS ventas (
                id_venta INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha TEXT NOT NULL,
                cantidad_items INTEGER NOT NULL,
                total REAL NOT NULL
            )""")
        self.conn.commit()

    def inicializar_datos(self):
        c = self.conn.cursor()
        c.execute("SELECT COUNT(*) FROM productos")
        if c.fetchone()[0] == 0:
            c.executemany(
                "INSERT INTO productos VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("PRD-001", "Harina", "Abarrotes", 1.50, 120, None),
                    ("PRD-002", "Leche Entera", "Lácteos", 2.20, 45, "2026-12-25"),
                    ("PRD-003", "Manzana", "Perecedero", 0.85, 8, "2026-12-18"),
                    ("PRD-004", "Queso Fresco", "Lácteos", 4.10, 4, "2026-12-20"),
                ],
            )
            self.conn.commit()


# ───────────────────────── Modelos (POO) ─────────────────────────
class Producto:
    def __init__(self, id_prod, nombre, categoria, precio, stock):
        self.id = id_prod
        self.nombre = nombre
        self.categoria = categoria
        self._precio = float(precio)
        self._stock = int(stock)

    def get_precio(self):
        return self._precio

    def get_stock(self):
        return self._stock

    def es_critico(self):
        return self._stock < STOCK_CRITICO

    def reducir_stock(self, cantidad):
        if self._stock >= cantidad:
            self._stock -= cantidad
            return True
        return False

    def obtener_detalle_extra(self):
        return "Estándar"


class ProductoPerecedero(Producto):
    def __init__(self, id_prod, nombre, categoria, precio, stock, fecha_vencimiento):
        super().__init__(id_prod, nombre, categoria, precio, stock)
        self.fecha_vencimiento = fecha_vencimiento

    def obtener_detalle_extra(self):
        return f"Vence: {self.fecha_vencimiento}"


class ProductoAbarrote(Producto):
    def obtener_detalle_extra(self):
        return "No perecedero"


# ───────────────────────── Lógica del sistema ─────────────────────────
class SistemaPOS:
    def __init__(self):
        self.db = BaseDatos()
        self.inventario = {}
        self.carrito = {}
        self.cargar_inventario()

    def cargar_inventario(self):
        self.inventario.clear()
        c = self.db.conn.cursor()
        c.execute("SELECT * FROM productos ORDER BY id")
        for id_p, nombre, cat, precio, stock, venc in c.fetchall():
            if venc:
                self.inventario[id_p] = ProductoPerecedero(id_p, nombre, cat, precio, stock, venc)
            else:
                self.inventario[id_p] = ProductoAbarrote(id_p, nombre, cat, precio, stock)

    def lineas_carrito(self):
        return [(self.inventario[i], q, self.inventario[i].get_precio() * q)
                for i, q in self.carrito.items() if i in self.inventario]

    def totales(self):
        subtotal = sum(l[2] for l in self.lineas_carrito())
        return subtotal, subtotal * IVA, subtotal * (1 + IVA)

    def agregar_al_carrito(self, id_p):
        prod = self.inventario.get(id_p)
        if not prod:
            return "Código no válido."
        if prod.get_stock() <= self.carrito.get(id_p, 0):
            return "Stock insuficiente."
        self.carrito[id_p] = self.carrito.get(id_p, 0) + 1
        return None

    def quitar_del_carrito(self, id_p):
        if self.carrito.get(id_p, 0) > 1:
            self.carrito[id_p] -= 1
        else:
            self.carrito.pop(id_p, None)

    def cobrar(self):
        if not self.carrito:
            return None, "El carrito está vacío."
        _, _, total = self.totales()
        c = self.db.conn.cursor()
        total_items = 0
        for id_p, cant in self.carrito.items():
            prod = self.inventario[id_p]
            if prod.reducir_stock(cant):
                total_items += cant
                c.execute("UPDATE productos SET stock = ? WHERE id = ?", (prod.get_stock(), id_p))
        c.execute(
            "INSERT INTO ventas (fecha, cantidad_items, total) VALUES (?, ?, ?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), total_items, total),
        )
        self.db.conn.commit()
        ticket = c.lastrowid
        self.carrito.clear()
        self.cargar_inventario()
        return (ticket, total), None

    def agregar_producto(self, nombre, cat, precio, stock, venc):
        c = self.db.conn.cursor()
        c.execute("SELECT COALESCE(MAX(CAST(SUBSTR(id, 5) AS INTEGER)), 0) FROM productos")
        nuevo_id = f"PRD-{c.fetchone()[0] + 1:03d}"
        c.execute("INSERT INTO productos VALUES (?, ?, ?, ?, ?, ?)",
                  (nuevo_id, nombre, cat, precio, stock, venc))
        self.db.conn.commit()
        self.cargar_inventario()

    def eliminar_producto(self, id_p):
        self.db.conn.execute("DELETE FROM productos WHERE id = ?", (id_p,))
        self.db.conn.commit()
        self.carrito.pop(id_p, None)
        self.cargar_inventario()

    def reporte(self):
        c = self.db.conn.cursor()
        c.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM ventas")
        num, total = c.fetchone()
        c.execute("SELECT id_venta, fecha, cantidad_items, total FROM ventas ORDER BY id_venta DESC")
        ventas = c.fetchall()
        alertas = [p for p in self.inventario.values() if p.es_critico()]
        return num, total, alertas, ventas


# ───────────────────────── Plantillas HTML ─────────────────────────
TEMPLATES = {
    "base.html": """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Punto de venta</title>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:wght@500;700&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500&display=swap">
<style>
:root{--bg:#e8edf0;--panel:#fff;--ink:#16222c;--muted:#5d6d7a;--line:#cfd8de;--accent:#0b6b5c;--accent-ink:#fff;--warn:#a8520a;--warn-bg:#fdeedd;--ticket:#fbf8ef}
@media (prefers-color-scheme:dark){:root{--bg:#10171c;--panel:#18222a;--ink:#e6edf1;--muted:#93a3ae;--line:#2b3943;--accent:#3fb59f;--accent-ink:#06201b;--warn:#f0a35e;--warn-bg:#35240f;--ticket:#1d2830}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "IBM Plex Sans",system-ui,sans-serif}
header{background:var(--panel);border-bottom:1px solid var(--line);display:flex;gap:2rem;align-items:center;padding:.75rem 1.5rem;flex-wrap:wrap}
header h1{font:700 1.25rem "Bricolage Grotesque",system-ui,sans-serif;margin:0}
nav{display:flex;gap:.25rem}
nav a{color:var(--muted);text-decoration:none;padding:.4rem .8rem;border-radius:6px}
nav a:hover{color:var(--ink)}
nav a.on{background:var(--accent);color:var(--accent-ink)}
a:focus-visible,button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
main{max-width:1150px;margin:1.5rem auto;padding:0 1.5rem}
h2{font:700 1.4rem "Bricolage Grotesque",system-ui,sans-serif;margin:0 0 1rem}
.msg{padding:.7rem 1rem;border-radius:6px;margin-bottom:1rem;background:var(--panel);border-left:4px solid var(--accent)}
.msg.error{border-color:var(--warn);background:var(--warn-bg)}
.layout{display:grid;grid-template-columns:1fr 340px;gap:1.5rem;align-items:start}
@media(max-width:800px){.layout{grid-template-columns:1fr}}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:.75rem}
.prod{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:1rem;display:flex;flex-direction:column;gap:.25rem}
.prod b{font-weight:500;font-size:1.05rem}
.prod small{color:var(--muted)}
.price{font:500 1.2rem "IBM Plex Mono",monospace}
.tag{display:inline-block;font-size:.8rem;padding:.1rem .5rem;border-radius:4px;background:var(--warn-bg);color:var(--warn);width:fit-content}
button,.btn{font:inherit;cursor:pointer;border:0;border-radius:6px;padding:.5rem .9rem;background:var(--accent);color:var(--accent-ink)}
button.sec{background:transparent;color:var(--ink);border:1px solid var(--line)}
button.sm{padding:.15rem .55rem}
button:disabled{opacity:.45;cursor:not-allowed}
.ticket{background:var(--ticket);border:1px dashed var(--muted);border-radius:4px;padding:1.25rem;font-family:"IBM Plex Mono",monospace;font-size:.92rem;position:sticky;top:1rem}
.ticket h3{margin:0 0 .75rem;font:700 1rem "IBM Plex Mono",monospace}
.row{display:flex;justify-content:space-between;gap:.5rem;align-items:center;padding:.2rem 0}
.row.total{border-top:1px dashed var(--muted);margin-top:.5rem;padding-top:.5rem;font-weight:500;font-size:1.1rem}
.vacio{color:var(--muted)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:8px;overflow:hidden}
th,td{text-align:left;padding:.6rem .9rem;border-bottom:1px solid var(--line)}
th{font-weight:500;color:var(--muted);font-size:.9rem}
td.num,th.num{text-align:right;font-family:"IBM Plex Mono",monospace}
.scroll{overflow-x:auto}
form.add{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:.75rem;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:1rem;margin-top:1.5rem;align-items:end}
label{display:flex;flex-direction:column;font-size:.9rem;color:var(--muted);gap:.2rem}
input,select{font:inherit;padding:.45rem .6rem;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink)}
.stats{display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1.5rem}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:1rem 1.25rem;min-width:180px}
.stat span{display:block;color:var(--muted);font-size:.9rem}
.stat strong{font:500 1.6rem "IBM Plex Mono",monospace}
</style>
</head>
<body>
<header>
  <h1>Punto de venta</h1>
  <nav>
    <a href="{{ url_for('pos') }}" class="{{ 'on' if active=='pos' }}">Caja</a>
    <a href="{{ url_for('inventario') }}" class="{{ 'on' if active=='inv' }}">Inventario</a>
    <a href="{{ url_for('reportes') }}" class="{{ 'on' if active=='rep' }}">Reportes</a>
  </nav>
</header>
<main>
  {% for cat, m in get_flashed_messages(with_categories=true) %}
    <div class="msg {{ cat }}" role="status">{{ m }}</div>
  {% endfor %}
  {% block content %}{% endblock %}
</main>
</body>
</html>""",

    "pos.html": """{% extends "base.html" %}
{% block content %}
<div class="layout">
  <section>
    <h2>Productos</h2>
    <div class="grid">
    {% for p in productos %}
      <form class="prod" method="post" action="{{ url_for('agregar', id_p=p.id) }}">
        <b>{{ p.nombre }}</b>
        <small>{{ p.categoria }} · {{ p.obtener_detalle_extra() }}</small>
        <span class="price">${{ '%.2f'|format(p.get_precio()) }}</span>
        <small>Stock: {{ p.get_stock() }}</small>
        {% if p.es_critico() %}<span class="tag">Stock crítico</span>{% endif %}
        <button type="submit" {{ 'disabled' if p.get_stock() == 0 }}>Agregar al carrito</button>
      </form>
    {% endfor %}
    </div>
  </section>

  <aside class="ticket">
    <h3>Carrito actual</h3>
    {% for p, q, sub in lineas %}
      <div class="row">
        <span>{{ p.nombre }} ×{{ q }}</span>
        <span>${{ '%.2f'|format(sub) }}</span>
      </div>
      <div class="row">
        <form method="post" action="{{ url_for('quitar', id_p=p.id) }}"><button class="sec sm" aria-label="Quitar uno de {{ p.nombre }}">−</button></form>
      </div>
    {% else %}
      <p class="vacio">El carrito está vacío. Agrega un producto para empezar.</p>
    {% endfor %}
    <div class="row total"><span>Subtotal</span><span>${{ '%.2f'|format(subtotal) }}</span></div>
    <div class="row"><span>IVA (16%)</span><span>${{ '%.2f'|format(iva) }}</span></div>
    <div class="row total"><span>TOTAL</span><span>${{ '%.2f'|format(total) }}</span></div>
    <form method="post" action="{{ url_for('cobrar') }}" style="margin-top:1rem">
      <button style="width:100%" {{ 'disabled' if not lineas }}>Cobrar</button>
    </form>
  </aside>
</div>
{% endblock %}""",

    "inventario.html": """{% extends "base.html" %}
{% block content %}
<h2>Inventario</h2>
<div class="scroll"><table>
  <tr><th>ID</th><th>Nombre</th><th>Categoría</th><th class="num">Precio</th><th class="num">Stock</th><th>Detalle</th><th></th></tr>
  {% for p in productos %}
  <tr>
    <td>{{ p.id }}</td><td>{{ p.nombre }}</td><td>{{ p.categoria }}</td>
    <td class="num">${{ '%.2f'|format(p.get_precio()) }}</td>
    <td class="num">{{ p.get_stock() }}</td>
    <td>{{ p.obtener_detalle_extra() }} {% if p.es_critico() %}<span class="tag">Stock crítico</span>{% endif %}</td>
    <td><form method="post" action="{{ url_for('eliminar', id_p=p.id) }}"
              onsubmit="return confirm('¿Eliminar {{ p.nombre }}?')"><button class="sec sm">Eliminar</button></form></td>
  </tr>
  {% endfor %}
</table></div>

<form class="add" method="post" action="{{ url_for('nuevo') }}">
  <label>Nombre<input name="nombre" required></label>
  <label>Categoría
    <select name="categoria"><option>Abarrotes</option><option>Lácteos</option><option>Perecedero</option></select>
  </label>
  <label>Precio<input name="precio" type="number" step="0.01" min="0" required></label>
  <label>Stock<input name="stock" type="number" min="0" required></label>
  <label>Vencimiento (opcional)<input name="venc" type="date"></label>
  <button>Guardar producto</button>
</form>
{% endblock %}""",

    "reportes.html": """{% extends "base.html" %}
{% block content %}
<h2>Reportes</h2>
<div class="stats">
  <div class="stat"><span>Ventas acumuladas</span><strong>${{ '%.2f'|format(total) }}</strong></div>
  <div class="stat"><span>Transacciones</span><strong>{{ num }}</strong></div>
  <div class="stat"><span>Stock crítico (&lt;10)</span>
    <strong style="font-size:1rem">{{ alertas|map(attribute='nombre')|join(', ') or 'Ninguno' }}</strong></div>
</div>
<div class="scroll"><table>
  <tr><th>Ticket</th><th>Fecha</th><th class="num">Ítems</th><th class="num">Total</th></tr>
  {% for v in ventas %}
  <tr><td>#{{ v[0] }}</td><td>{{ v[1] }}</td><td class="num">{{ v[2] }}</td><td class="num">${{ '%.2f'|format(v[3]) }}</td></tr>
  {% else %}
  <tr><td colspan="4" class="vacio">Aún no hay ventas. Cobra desde la caja y aparecerán aquí.</td></tr>
  {% endfor %}
</table></div>
{% endblock %}""",
}


# ───────────────────────── Aplicación Flask ─────────────────────────
app = Flask(__name__)
app.secret_key = "cambia-esta-clave"
app.jinja_loader = DictLoader(TEMPLATES)
sistema = SistemaPOS()


@app.route("/")
def pos():
    subtotal, iva, total = sistema.totales()
    return render_template("pos.html", active="pos", productos=sistema.inventario.values(),
                           lineas=sistema.lineas_carrito(), subtotal=subtotal, iva=iva, total=total)


@app.post("/agregar/<id_p>")
def agregar(id_p):
    error = sistema.agregar_al_carrito(id_p)
    if error:
        flash(error, "error")
    return redirect(url_for("pos"))


@app.post("/quitar/<id_p>")
def quitar(id_p):
    sistema.quitar_del_carrito(id_p)
    return redirect(url_for("pos"))


@app.post("/cobrar")
def cobrar():
    resultado, error = sistema.cobrar()
    if error:
        flash(error, "error")
    else:
        ticket, total = resultado
        flash(f"Venta guardada. Ticket #{ticket} por ${total:.2f}")
    return redirect(url_for("pos"))


@app.route("/inventario")
def inventario():
    return render_template("inventario.html", active="inv", productos=sistema.inventario.values())


@app.post("/inventario/nuevo")
def nuevo():
    try:
        sistema.agregar_producto(
            request.form["nombre"].strip(), request.form["categoria"],
            float(request.form["precio"]), int(request.form["stock"]),
            request.form.get("venc") or None,
        )
        flash("Producto guardado.")
    except ValueError:
        flash("Revisa el precio y el stock: deben ser números.", "error")
    return redirect(url_for("inventario"))


@app.post("/inventario/eliminar/<id_p>")
def eliminar(id_p):
    sistema.eliminar_producto(id_p)
    flash("Producto eliminado.")
    return redirect(url_for("inventario"))


@app.route("/reportes")
def reportes():
    num, total, alertas, ventas = sistema.reporte()
    return render_template("reportes.html", active="rep", num=num, total=total,
                           alertas=alertas, ventas=ventas)


if __name__ == "__main__":
    app.run(debug=True)