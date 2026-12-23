import asyncio
import json
import time
from datetime import datetime, timedelta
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



def parse_deadline(value, now=None, label="cierre"):
    if not value.strip():
        return None
    try:
        local = datetime.strptime(value.strip(), '%d/%m/%Y %H:%M')
    except ValueError:
        raise ValueError(f'Usa DD/MM/AAAA HH:MM para {label}, en hora de Chile.') from None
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
        raise ValueError(f'La fecha y hora de {label} deben estar en el futuro.')
    return stamp


def parse_war_start(value, default_hour=None, now=None):
    text = value.strip()
    parts = text.split(maxsplit=1)
    if parts and parts[0].casefold() in ('hoy', 'mañana', 'manana'):
        reference = time.time() if now is None else now
        today = datetime.fromtimestamp(reference, ZoneInfo('America/Santiago')).date()
        date = today + timedelta(days=0 if parts[0].casefold() == 'hoy' else 1)
        hour = parts[1].strip() if len(parts) == 2 else default_hour
        if not hour:
            raise ValueError('Indica la hora, por ejemplo Hoy 21:00, o configura /horarios para escribir solo Hoy o Mañana.')
        text = f"{date.strftime('%d/%m/%Y')} {hour}"
        now = reference
    try:
        return parse_deadline(text, now=now, label='la guerra')
    except ValueError as error:
        if str(error).startswith('Usa DD/MM'):
            raise ValueError('Usa Hoy 21:00, Mañana 21:00 o DD/MM/AAAA HH:MM, en hora de Chile.') from None
        raise


def parse_war_kind(value):
    normalized = value.strip().casefold()
    if normalized in ('node', 'nodewar', 'node war', 'nw'):
        return 'node'
    if normalized in ('asedio', 'siege'):
        return 'siege'
    raise ValueError('En tipo escribe Node War o Asedio.')


def war_end(event):
    if event.get('starts_at') is None:
        return None
    return event['starts_at'] + (7200 if event.get('kind') == 'siege' else 3600)


def registration_close(starts_at):
    if starts_at is None:
        return None
    if type(starts_at) is not int:
        raise ValueError('La fecha de la guerra debe ser válida.')
    return starts_at - 30 * 60


def is_closed(event, now=None):
    deadline = registration_close(event['starts_at']) if event.get('starts_at') is not None else event.get('closes_at')
    return bool(event.get('finished')) or bool(event['closed']) or (deadline is not None and deadline <= (time.time() if now is None else now))



def validate_schedule(starts_at, closes_at, require_start=False):
    now = time.time()
    if require_start and starts_at is None:
        raise ValueError('Indica la fecha y hora de la guerra.')
    for value in (starts_at, closes_at):
        automatic_close = starts_at is not None and value == registration_close(starts_at)
        if value is not None and (type(value) is not int or (value <= now and not automatic_close)):
            raise ValueError('Las fechas deben estar en el futuro.')
    if starts_at is not None and closes_at is not None and closes_at > starts_at:
        raise ValueError('El cierre de inscripciones no puede ser posterior al inicio de la guerra.')


def check_round(event, expected_round):
    if expected_round is not None and event['round'] != expected_round:
        raise ValueError('La guerra cambió. Abre de nuevo las opciones del anuncio actual.')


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
                CREATE TABLE IF NOT EXISTS absences (
                    guild INTEGER NOT NULL, user INTEGER NOT NULL,
                    starts_at INTEGER NOT NULL, ends_at INTEGER NOT NULL,
                    days INTEGER NOT NULL, revision INTEGER NOT NULL,
                    PRIMARY KEY(guild,user));
                CREATE TABLE IF NOT EXISTS participation_config (
                    guild INTEGER PRIMARY KEY, role INTEGER, revision INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE IF NOT EXISTS participation_roles (
                    guild INTEGER, user INTEGER, role INTEGER, applied INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(guild,user,role));
                CREATE TABLE IF NOT EXISTS war_reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, war INTEGER NOT NULL, round INTEGER NOT NULL,
                    starts_at INTEGER NOT NULL, phase TEXT NOT NULL, batch INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending', attempted_at INTEGER, message INTEGER,
                    content TEXT NOT NULL, mentions TEXT NOT NULL,
                    UNIQUE(war,round,starts_at,phase,batch));
                CREATE TABLE IF NOT EXISTS info_config (
                    guild INTEGER NOT NULL, section TEXT NOT NULL, data TEXT NOT NULL,
                    revision INTEGER NOT NULL, PRIMARY KEY(guild,section));
                CREATE TABLE IF NOT EXISTS info_panels (
                    guild INTEGER PRIMARY KEY, channel INTEGER NOT NULL, message INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS alliances (
                    guild INTEGER PRIMARY KEY, names TEXT NOT NULL, revision INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild INTEGER PRIMARY KEY, channel INTEGER NOT NULL, caller_role INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS profiles (
                    guild INTEGER, user INTEGER, main TEXT,
                    PRIMARY KEY(guild,user));
                CREATE TABLE IF NOT EXISTS wars (
                    id INTEGER PRIMARY KEY, guild INTEGER NOT NULL, channel INTEGER NOT NULL,
                    message INTEGER UNIQUE, server TEXT NOT NULL, required INTEGER NOT NULL,
                    caps TEXT NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS war_history (
                    war INTEGER REFERENCES wars(id), round INTEGER NOT NULL,
                    finished_at INTEGER NOT NULL, snapshot TEXT NOT NULL,
                    PRIMARY KEY(war,round));
                CREATE TABLE IF NOT EXISTS signups (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, war INTEGER REFERENCES wars(id),
                    user INTEGER NOT NULL, role TEXT, class TEXT, status TEXT NOT NULL,
                    UNIQUE(war,user));
            ''')
            # executescript confirma la transacción previa; migrar de forma atómica.
            await db.execute('BEGIN IMMEDIATE')
            profile_columns = {r['name'] for r in await (await db.execute('PRAGMA table_info(profiles)')).fetchall()}
            if 'family' in profile_columns:
                await db.execute('CREATE TABLE profiles_without_family (guild INTEGER, user INTEGER, main TEXT, PRIMARY KEY(guild,user))')
                await db.execute('INSERT INTO profiles_without_family SELECT guild,user,main FROM profiles')
                await db.execute('DROP TABLE profiles')
                await db.execute('ALTER TABLE profiles_without_family RENAME TO profiles')
            columns = {r['name'] for r in await (await db.execute('PRAGMA table_info(wars)')).fetchall()}
            for name, definition in [('closes_at', 'INTEGER'), ('starts_at', 'INTEGER'),
                                     ('round', 'INTEGER NOT NULL DEFAULT 1'),
                                     ('finished', 'INTEGER NOT NULL DEFAULT 0'),
                                     ('kind', "TEXT NOT NULL DEFAULT 'node'")]:
                if name not in columns:
                    await db.execute(f'ALTER TABLE wars ADD COLUMN {name} {definition}')
            await db.execute('UPDATE wars SET closes_at=starts_at-1800 WHERE starts_at IS NOT NULL AND finished=0')
            await db.execute('UPDATE wars SET closed=1 WHERE closes_at<=? AND finished=0 AND starts_at IS NOT NULL', (time.time(),))

    async def info_section(self, guild, section):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT data,revision FROM info_config WHERE guild=? AND section=?', (guild, section))).fetchone()
            return {'data': json.loads(row['data']), 'revision': row['revision']} if row else {'data': None, 'revision': 0}

    async def save_info_section(self, guild, section, data, revision):
        from .info_domain import validate_section
        validate_section(section, data)
        async with self.transaction() as db:
            row = await (await db.execute('SELECT revision FROM info_config WHERE guild=? AND section=?', (guild, section))).fetchone()
            if (row['revision'] if row else 0) != revision:
                raise ValueError('Otro administrador cambió esta configuración. Abre el comando de nuevo.')
            await db.execute('INSERT INTO info_config VALUES (?,?,?,?) ON CONFLICT(guild,section) DO UPDATE SET data=excluded.data,revision=excluded.revision',
                             (guild, section, json.dumps(data), revision + 1))

    async def info_panels(self):
        async with self.transaction() as db:
            return [dict(r) for r in await (await db.execute('SELECT * FROM info_panels')).fetchall()]

    async def bind_info(self, guild, channel, message):
        async with self.transaction() as db:
            await db.execute('INSERT INTO info_panels VALUES (?,?,?) ON CONFLICT(guild) DO UPDATE SET channel=excluded.channel,message=excluded.message', (guild, channel, message))

    async def alliance(self, guild):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT names,revision FROM alliances WHERE guild=?', (guild,))).fetchone()
            return {'names': json.loads(row['names']), 'revision': row['revision']} if row else {'names': [], 'revision': 0}

    async def save_alliance(self, guild, names, expected_revision, *, dissolve=False):
        names = [name.strip() for name in names]
        if dissolve:
            if names:
                raise ValueError('La disolución debe dejar la alianza vacía.')
        elif not 2 <= len(names) <= 20:
            raise ValueError('Indica entre 2 y 20 gremios, incluyendo el tuyo.')
        if any(not name or len(name) > 64 or any(c in name for c in '\n\r') for name in names):
            raise ValueError('Cada nombre debe tener entre 1 y 64 caracteres, en una línea.')
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError('Los nombres de los gremios no pueden repetirse.')
        async with self.transaction() as db:
            row = await (await db.execute('SELECT revision FROM alliances WHERE guild=?', (guild,))).fetchone()
            revision = row['revision'] if row else 0
            if revision != expected_revision:
                raise ValueError('Otro administrador cambió la alianza. Vuelve a abrir /ally.')
            await db.execute('INSERT INTO alliances VALUES (?,?,?) ON CONFLICT(guild) DO UPDATE SET names=excluded.names,revision=excluded.revision',
                             (guild, json.dumps(names), revision + 1))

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

    async def register(self, guild, user, main=None):
        if main is not None and main not in CLASSES:
            raise ValueError('Clase desconocida.')
        async with self.transaction() as db:
            await db.execute('INSERT INTO profiles(guild,user,main) VALUES (?,?,?) ON CONFLICT(guild,user) DO UPDATE SET main=excluded.main', (guild, user, main))

    async def create(self, guild, channel, server, required, caps, closes_at=None, starts_at=None, kind='node'):
        validate(server, required, caps)
        kind = parse_war_kind(kind)
        if starts_at is not None:
            closes_at = registration_close(starts_at)
        async with self.transaction() as db:
            if starts_at is None and closes_at is not None and (type(closes_at) is not int or closes_at <= time.time()):
                raise ValueError('La fecha de cierre ya pasó. Crea un nuevo borrador con una hora futura.')
            validate_schedule(starts_at, closes_at)
            cursor = await db.execute('INSERT INTO wars(guild,channel,server,required,caps,closes_at,starts_at,closed,kind) VALUES (?,?,?,?,?,?,?,?,?)',
                                      (guild, channel, server, required, json.dumps(caps), closes_at, starts_at, int(closes_at is not None and closes_at <= time.time()), kind))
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
            rows = await (await db.execute('''SELECT s.*, p.main FROM signups s
                LEFT JOIN profiles p ON p.user=s.user AND p.guild=? WHERE s.war=? ORDER BY s.seq''', (row['guild'], war))).fetchall()
            result['signups'] = [dict(r) for r in rows]
            return result

    async def respond(self, war, guild, user, role=None, class_name=None, caller=False, expected_round=None):
        if role is not None and role not in ROLES:
            raise ValueError('Rol desconocido.')
        if role == 'CALLER' and not caller:
            raise ValueError('Solo los usuarios con el rol de caller autorizado en este servidor pueden ocupar ese puesto.')
        if class_name and class_name not in CLASSES:
            raise ValueError('Clase desconocida.')
        async with self.transaction() as db:
            event = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=?', (war, guild))).fetchone()
            if event:
                check_round(dict(event), expected_round)
            if not event or is_closed(dict(event)):
                raise ValueError('Esta guerra no está abierta.')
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

    async def edit(self, war, guild, *, caps=None, closes_at=UNCHANGED, reopen=False, starts_at=UNCHANGED, expected_round=None, kind=UNCHANGED):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=? AND message IS NOT NULL', (war, guild))).fetchone()
            if not row:
                raise ValueError('No se encontró un anuncio publicado de esta guerra en este servidor.')
            event = dict(row)
            check_round(event, expected_round)
            if event['finished']:
                raise ValueError('Esta guerra ya terminó. Usa Preparar guerra en el anuncio.')
            if kind is not UNCHANGED:
                kind = parse_war_kind(kind)
                await db.execute('UPDATE wars SET kind=? WHERE id=?', (kind, war))
            if caps is not None:
                if set(caps) != set(ROLES) or any(type(n) is not int for n in caps.values()):
                    raise ValueError('Los cupos deben ser números enteros para los cinco roles.')
                required = sum(caps.values())
                validate(event['server'], required, caps)
            start = event['starts_at'] if starts_at is UNCHANGED else starts_at
            if starts_at is not UNCHANGED:
                if start is None:
                    raise ValueError('La guerra debe tener una fecha y hora para calcular su cierre.')
                validate_schedule(start, None)
            deadline = registration_close(start) if start is not None else (event['closes_at'] if closes_at is UNCHANGED else closes_at)
            if start is None and closes_at is not UNCHANGED and deadline is not None:
                if type(deadline) is not int or deadline <= time.time():
                    raise ValueError('La fecha y hora de cierre deben estar en el futuro.')
            if reopen and deadline is not None and deadline <= time.time():
                raise ValueError('Para reabrir, la guerra debe comenzar dentro de más de 30 minutos.')
            # Un cierre previo requiere reapertura explícita; adelantar la guerra
            # hasta su ventana de cierre bloquea inmediatamente las inscripciones.
            closed = 0 if reopen else int(is_closed(event))
            if deadline is not None and deadline <= time.time():
                closed = 1
            if starts_at is not UNCHANGED:
                await db.execute('UPDATE wars SET starts_at=? WHERE id=?', (start, war))
            if caps is not None:
                await db.execute('UPDATE wars SET caps=?,required=? WHERE id=?', (json.dumps(caps), required, war))
                await self.rebalance(db, war, caps)
            if closes_at is not UNCHANGED or start is not None:
                await db.execute('UPDATE wars SET closes_at=? WHERE id=?', (deadline, war))
            await db.execute('UPDATE wars SET closed=? WHERE id=?', (closed, war))

    async def finish(self, war, guild, expected_round):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=? AND message IS NOT NULL', (war, guild))).fetchone()
            if not row:
                raise ValueError('No se encontró el anuncio en este servidor.')
            event = dict(row)
            check_round(event, expected_round)
            if event['finished']:
                raise ValueError('Esta guerra ya está finalizada.')
            event['caps'] = json.loads(event['caps'])
            entries = await (await db.execute(
                'SELECT s.*,p.main FROM signups s LEFT JOIN profiles p ON p.user=s.user AND p.guild=? WHERE s.war=? ORDER BY s.seq',
                (guild, war))).fetchall()
            event['signups'] = [dict(r) for r in entries]
            await db.execute('INSERT INTO war_history VALUES (?,?,?,?)',
                             (war, event['round'], int(time.time()), json.dumps(event)))
            await db.execute('DELETE FROM signups WHERE war=?', (war,))
            await db.execute('UPDATE wars SET round=round+1,finished=1,closed=1,starts_at=NULL,closes_at=NULL WHERE id=?', (war,))
            return event['round'] + 1

    async def prepare(self, war, guild, expected_round, server, required, caps, starts_at, closes_at=None, kind='node'):
        validate(server, required, caps)
        kind = parse_war_kind(kind)
        closes_at = registration_close(starts_at)
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=? AND message IS NOT NULL', (war, guild))).fetchone()
            if not row:
                raise ValueError('No se encontró el anuncio en este servidor.')
            event = dict(row)
            check_round(event, expected_round)
            if not event['finished']:
                raise ValueError('Ya hay una guerra preparada en este anuncio.')
            validate_schedule(starts_at, closes_at, require_start=True)
            await db.execute('UPDATE wars SET server=?,required=?,caps=?,starts_at=?,closes_at=?,finished=0,closed=?,kind=? WHERE id=?',
                             (server, required, json.dumps(caps), starts_at, closes_at, int(closes_at <= time.time()), kind, war))

    async def history(self, war, guild):
        async with self.transaction() as db:
            rows = await (await db.execute('SELECT h.snapshot FROM war_history h JOIN wars w ON w.id=h.war WHERE w.id=? AND w.guild=? ORDER BY h.round', (war, guild))).fetchall()
            return [json.loads(row['snapshot']) for row in rows]

    async def close(self, war, guild, expected_round=None):
        async with self.transaction() as db:
            row = await (await db.execute('SELECT * FROM wars WHERE id=? AND guild=?', (war, guild))).fetchone()
            if not row:
                raise ValueError('No se encontró la guerra en este servidor.')
            check_round(dict(row), expected_round)
            await db.execute('UPDATE wars SET closed=1 WHERE id=? AND guild=?', (war, guild))
