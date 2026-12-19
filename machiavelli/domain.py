import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

ROLES = ('CALLER', 'MAIN BALL', 'DEFENSA', 'ARTILLEROS', 'BANDERA')
SERVERS = {'Balenos1': 'T1', 'Serendia1': 'T1', 'Edania1': 'T2',
           'Valencia1': 'T2', 'Ulukita1': 'T3', 'Calpheon1': 'T3'}
# Catálogo editable: https://www.sa.playblackdesert.com/es-MX/GameInfo/Class/Main
CLASSES = ('Guerrero', 'Ranger', 'Hechicera', 'Gigante', 'Domadora', 'Musa',
           'Maehwa', 'Valquiria', 'Kunoichi', 'Ninja', 'Mago', 'Bruja', 'Striker',
           'Mystic', 'Lahn', 'Arquero', 'Dark Knight', 'Shai', 'Guardiana',
           'Hashashin', 'Nova', 'Sage', 'Corsair', 'Drakania', 'Wusa', 'Maegu',
           'Erudita', 'Dosa', 'Deadeye', 'Wukong', 'Serafín', 'Agent')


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

    async def create(self, guild, channel, server, required, caps):
        validate(server, required, caps)
        async with self.transaction() as db:
            cursor = await db.execute('INSERT INTO wars(guild,channel,server,required,caps) VALUES (?,?,?,?,?)',
                                      (guild, channel, server, required, json.dumps(caps)))
            return cursor.lastrowid

    async def bind(self, war, message):
        async with self.transaction() as db:
            await db.execute('UPDATE wars SET message=? WHERE id=?', (message, war))

    async def wars(self):
        async with self.transaction() as db:
            return [dict(r) for r in await (await db.execute('SELECT * FROM wars WHERE message IS NOT NULL AND closed=0')).fetchall()]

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
            if not event or event['closed']:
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
            for name in ROLES:
                rows = await (await db.execute('SELECT seq FROM signups WHERE war=? AND role=? ORDER BY seq', (war, name))).fetchall()
                for index, row in enumerate(rows):
                    await db.execute('UPDATE signups SET status=? WHERE seq=?',
                                     ('yes' if index < caps[name] else 'waiting', row['seq']))
            row = await (await db.execute('SELECT status FROM signups WHERE war=? AND user=?', (war, user))).fetchone()
            return row['status']

    async def close(self, war, guild):
        async with self.transaction() as db:
            await db.execute('UPDATE wars SET closed=1 WHERE id=? AND guild=?', (war, guild))
