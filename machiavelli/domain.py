import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

UNCHANGED = object()

ROLES = ('CALLER', 'MAIN BALL', 'DEFENSA', 'ARTILLEROS', 'BANDERA')
SERVERS = {'Balenos1': 'T1', 'Serendia1': 'T1', 'Edania1': 'T2',
           'Valencia1': 'T2', 'Ulukita1': 'T3', 'Calpheon1': 'T3'}
# Catálogo editable: https://www.sa.playblackdesert.com/es-MX/GameInfo/Class/Main
CLASSES = ('Guerrero', 'Ranger', 'Hechicera', 'Gigante', 'Domadora', 'Musa',
           'Maehwa', 'Valquiria', 'Kunoichi', 'Ninja', 'Mago', 'Bruja', 'Striker',
           'Mystic', 'Lahn', 'Arquero', 'Dark Knight', 'Shai', 'Guardiana',
           'Hashashin', 'Nova', 'Sage', 'Corsair', 'Drakania', 'Wusa', 'Maegu',
           'Erudita', 'Dosa', 'Deadeye', 'Wukong', 'Serafín', 'Agent')



def parse_deadline(value, now=None):
    if not value.strip():
        return None
    try:
        local = datetime.strptime(value.strip(), '%d/%m/%Y %H:%M')
    except ValueError:
        raise ValueError('Usa DD/MM/AAAA HH:MM para el cierre, en hora de Chile, o deja el campo vacío.') from None
    zone = ZoneInfo('America/Santiago')
    candidates = set()
    for fold in (0, 1):
        aware = local.replace(tzinfo=zone, fold=fold)
        stamp = int(aware.timestamp())
        if datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == local:
            candidates.add(stamp)
    if len(candidates) != 1:
        raise ValueError('Esa hora no existe o se repite por el cambio de horario de Chile. Elige otra hora.')
    stamp = candidates.pop()
    if stamp <= (time.time() if now is None else now):
        raise ValueError('La fecha y hora de cierre deben estar en el futuro.')
    return stamp


def is_closed(event, now=None):
    deadline = event.get('closes_at')
    return bool(event['closed']) or (deadline is not None and deadline <= (time.time() if now is None else now))


def validate(server, required, caps):
    if server not in SERVERS:
        raise ValueError('Selecciona un servidor válido.')
    if not 1 <= required <= 200:
        raise ValueError('Los jugadores requeridos deben estar entre 1 y 200.')
    if set(caps) != set(ROLES) or any(type(n) is not int or not 0 <= n <= 200 for n in caps.values()):
        raise ValueError('Cada rol debe tener entre 0 y 200 cupos.')
    if sum(caps.values()) != required:
        raise ValueError('La suma de los cupos de los roles debe ser igual a los jugadores requeridos.')


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.lock = asyncio.Lock()

    @asynccontextmanager
    async def transaction(self):
        async with self.lock:
            async with aiosqlite.connect(self.path) as db:
                db.row_factory = aiosqlite.Row
                await db.execute('PRAGMA foreign_keys=ON')
                await db.execute('BEGIN IMMEDIATE')
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise

    async def init(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        async with self.transaction() as db:
            await db.executescript('''
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild INTEGER PRIMARY KEY, channel INTEGER NOT NULL, caller_role INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS profiles (
                    guild INTEGER, user INTEGER, family TEXT NOT NULL, main TEXT,
                    PRIMARY KEY(guild,user));
                CREATE TABLE IF NOT EXISTS wars (
                    id INTEGER PRIMARY KEY, guild INTEGER NOT NULL, channel INTEGER NOT NULL,
                    message INTEGER UNIQUE, server TEXT NOT NULL, required INTEGER NOT NULL,
                    caps TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS signups (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, war INTEGER REFERENCES wars(id),
                    user INTEGER NOT NULL, role TEXT, class TEXT, status TEXT NOT NULL,
                    UNIQUE(war,user));
            ''')
            columns = {r['name'] for r in await (await db.execute('PRAGMA table_info(wars)')).fetchall()}
            if 'closes_at' not in columns:
                await db.execute('ALTER TABLE wars ADD COLUMN closes_at INTEGER')

    async def settings(self, guild):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM guild_settings WHERE guild=?', (guild,))).fetchone()
            return dict(row) if row else None

    async def configure(self, guild, channel, caller_role):
        if any(type(value) is not int or value <= 0 for value in (guild, channel, caller_role)):
            raise ValueError('Elige un canal y un rol válidos.')
        async with self.transaction() as db:
            await db.execute('INSERT INTO guild_settings VALUES (?,?,?) ON CONFLICT(guild) DO UPDATE SET channel=excluded.channel, caller_role=excluded.caller_role', (guild, channel, caller_role))

    async def profile(self, guild, user):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM profiles WHERE guild=? AND user=?', (guild, user))).fetchone()
            return dict(row) if row else None

    async def register(self, guild, user, family, main=None):
        family = family.strip()
        if not 1 <= len(family) <= 32 or '\n' in family:
            raise ValueError('El nombre de Familia debe tener entre 1 y 32 caracteres, en una línea.')
        if main and main not in CLASSES:
            raise ValueError('Clase desconocida.')
        async with self.transaction() as db:
            await db.execute('INSERT INTO profiles VALUES (?,?,?,?) ON CONFLICT(guild,user) DO UPDATE SET family=excluded.family, main=excluded.main', (guild, user, family, main))

    async def create(self, guild, channel, server, required, caps, closes_at=None):
        validate(server, required, caps)
        async with self.transaction() as db:
            if closes_at is not None and (type(closes_at) is not int or closes_at <= time.time()):
                raise ValueError('La fecha de cierre ya pasó. Crea un nuevo borrador con una hora futura.')
            cursor = await db.execute('INSERT INTO wars(guild,channel,server,required,caps,closes_at) VALUES (?,?,?,?,?,?)',
                                      (guild, channel, server, required, json.dumps(caps), closes_at))
            return cursor.lastrowid

    async def bind(self, war, message):
        async with self.transaction() as db:
            await db.execute('UPDATE wars SET message=? WHERE id=?', (message, war))

    async def wars(self, include_closed=False):
        async with self.transaction() as db:
            query = 'SELECT * FROM wars WHERE message IS NOT NULL'
            if not include_closed:
                query += ' AND closed=0'
            return [dict(r) for r in await (await db.execute(query)).fetchall()]

    async def close_due(self):
        async with self.transaction() as db:
            rows = await (await db.execute('SELECT id FROM wars WHERE closed=0 AND closes_at<=?', (time.time(),))).fetchall()
            ids = [r['id'] for r in rows]
            if ids:
                await db.executemany('UPDATE wars SET closed=1 WHERE id=?', [(war,) for war in ids])
            return ids

    async def snapshot(self, war):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=?', (war,))).fetchone()
            if not row:
                raise ValueError('No se encontró esta guerra.')
            result = dict(row)
            result['caps'] = json.loads(result['caps'])
            rows = await (await db.execute('''SELECT s.*, p.family, p.main FROM signups s
                JOIN profiles p ON p.user=s.user AND p.guild=? WHERE s.war=? ORDER BY s.seq''', (row['guild'], war))).fetchall()
            result['signups'] = [dict(r) for r in rows]
            return result

    async def respond(self, war, guild, user, role=None, class_name=None, caller=False):
        if role is not None and role not in ROLES:
            raise ValueError('Rol desconocido.')
        if role == 'CALLER' and not caller:
            raise ValueError('Solo los usuarios con el rol de caller autorizado en este servidor pueden ocupar ese puesto.')
        if class_name and class_name not in CLASSES:
            raise ValueError('Clase desconocida.')
        async with self.transaction() as db:
            event = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=?', (war, guild))).fetchone()
            if not event or is_closed(dict(event)):
                raise ValueError('Esta guerra no está abierta.')
            profile = await (await db.execute('SELECT * FROM profiles WHERE guild=? AND user=?', (guild, user))).fetchone()
            if not profile:
                raise ValueError('Primero registra tu nombre de Familia con /registro.')
            old = await (await db.execute('SELECT * FROM signups WHERE war=? AND user=?', (war, user))).fetchone()
            if old and old['role'] == role and old['status'] != 'no':
                # Cambiar la clase o repetir el clic no altera la prioridad.
                await db.execute('UPDATE signups SET class=? WHERE war=? AND user=?', (class_name, war, user))
            else:
                await db.execute('DELETE FROM signups WHERE war=? AND user=?', (war, user))
                await db.execute('INSERT INTO signups(war,user,role,class,status) VALUES (?,?,?,?,?)',
                                 (war, user, role, class_name, 'waiting' if role else 'no'))
            caps = json.loads(event['caps'])
            await self.rebalance(db, war, caps)
            row = await (await db.execute('SELECT status FROM signups WHERE war=? AND user=?', (war, user))).fetchone()
            return row['status']

    @staticmethod
    async def rebalance(db, war, caps):
        for name in ROLES:
            rows = await (await db.execute('SELECT seq FROM signups WHERE war=? AND role=? ORDER BY seq', (war, name))).fetchall()
            for index, row in enumerate(rows):
                await db.execute('UPDATE signups SET status=? WHERE seq=?',
                                 ('yes' if index < caps[name] else 'waiting', row['seq']))

    async def edit(self, war, guild, *, caps=None, closes_at=UNCHANGED, reopen=False):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=? AND message IS NOT NULL', (war, guild))).fetchone()
            if not row:
                raise ValueError('No se encontró un anuncio publicado de esta guerra en este servidor.')
            event = dict(row)
            if caps is not None:
                if set(caps) != set(ROLES) or any(type(n) is not int for n in caps.values()):
                    raise ValueError('Los cupos deben ser números enteros para los cinco roles.')
                required = sum(caps.values())
                validate(event['server'], required, caps)
            deadline = event['closes_at'] if closes_at is UNCHANGED else closes_at
            if closes_at is not UNCHANGED and deadline is not None:
                if type(deadline) is not int or deadline <= time.time():
                    raise ValueError('La fecha y hora de cierre deben estar en el futuro.')
            if reopen and deadline is not None and deadline <= time.time():
                raise ValueError('Para reabrir, establece una fecha futura o elimina el cierre automático.')
            # Mantener cerrado si venció mientras el formulario estaba abierto,
            # salvo que el administrador pida explícitamente reabrir.
            closed = 0 if reopen else int(is_closed(event))
            if caps is not None:
                await db.execute('UPDATE wars SET caps=?,required=? WHERE id=?', (json.dumps(caps), required, war))
                await self.rebalance(db, war, caps)
            if closes_at is not UNCHANGED:
                await db.execute('UPDATE wars SET closes_at=? WHERE id=?', (deadline, war))
            await db.execute('UPDATE wars SET closed=? WHERE id=?', (closed, war))

    async def close(self, war, guild):
        async with self.transaction() as db:
            await db.execute('UPDATE wars SET closed=1 WHERE id=? AND guild=?', (war, guild))
