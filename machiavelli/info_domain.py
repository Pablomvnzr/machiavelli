"""Validación y calendario del panel informativo (hora local de Chile)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import time
import unicodedata

ZONE = ZoneInfo('America/Santiago')
DAYS = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')


def normalized(text):
    return ''.join(c for c in unicodedata.normalize('NFD', text.strip().lower()) if not unicodedata.combining(c))


def parse_day(text):
    for index, day in enumerate(DAYS):
        if normalized(text) == normalized(day):
            return index
    raise ValueError('Escribe un día de la semana, por ejemplo lunes o sábado.')


def parse_hour(text):
    try:
        value = datetime.strptime(text.strip(), '%H:%M')
    except ValueError:
        raise ValueError('Usa una hora válida en formato HH:MM de 24 horas.') from None
    return value.strftime('%H:%M')


def parse_session(text):
    parts = text.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        raise ValueError('Indica día y hora, por ejemplo viernes 21:30.')
    return {'day': parse_day(parts[0]), 'hour': parse_hour(parts[1])}


def next_weekly(day, hour, now=None):
    """Siguiente ocurrencia; saltar horas inexistentes y elegir primer fold futuro."""
    now = time.time() if now is None else now
    local = datetime.fromtimestamp(now, ZONE)
    h, m = map(int, hour.split(':'))
    for offset in range(15):
        date = local.date() + timedelta(days=offset)
        if date.weekday() != day:
            continue
        naive = datetime.combine(date, datetime.min.time()).replace(hour=h, minute=m)
        stamps = set()
        for fold in (0, 1):
            stamp = int(naive.replace(tzinfo=ZONE, fold=fold).timestamp())
            if stamp > now and datetime.fromtimestamp(stamp, ZONE).replace(tzinfo=None) == naive:
                stamps.add(stamp)
        if stamps:
            return min(stamps)
    raise ValueError('No se pudo calcular la siguiente fecha del horario.')


def validate_section(section, data):
    if section == 'intro':
        if not isinstance(data, str) or not 1 <= len(data.strip()) <= 700:
            raise ValueError('Escribe una introducción de entre 1 y 700 caracteres.')
    elif section == 'schedule':
        if data is None:
            return
        if (not isinstance(data.get('days'), list) or not data['days'] or
                any(type(d) is not int or not 0 <= d <= 6 for d in data['days']) or
                len(set(data['days'])) != len(data['days'])):
            raise ValueError('Selecciona los días de juego.')
        if parse_hour(data['hour']) != data['hour']:
            raise ValueError('Usa HH:MM para el horario.')
    elif section == 'bosses':
        if data is None:
            return
        order, sessions = data['order'], data['sessions']
        if not 1 <= len(order) <= 10 or any(not n.strip() or len(n) > 64 or '\n' in n or '\r' in n for n in order):
            raise ValueError('Indica entre 1 y 10 bosses, un nombre por línea (máximo 64 caracteres).')
        if len({normalized(n) for n in order}) != len(order):
            raise ValueError('Cada boss se indica una vez; el panel mostrará las dos rondas.')
        if len(sessions) not in (1, 2):
            raise ValueError('Configura una o dos jornadas.')
        for session in sessions:
            if type(session['day']) is not int or not 0 <= session['day'] <= 6:
                raise ValueError('Día inválido.')
            if parse_hour(session['hour']) != session['hour']:
                raise ValueError('Usa HH:MM para el horario.')
        if len(sessions) == 2 and sessions[0]['day'] == sessions[1]['day']:
            raise ValueError('Si las dos rondas son el mismo día, deja vacía la segunda jornada.')
    elif section == 'conflicts':
        if not isinstance(data, list) or len(data) > 20:
            raise ValueError('Puedes registrar hasta 20 gremios enemigos.')
        names = [r['name'].strip() for r in data]
        if any(not n or len(n) > 64 or '\n' in n or '\r' in n for n in names) or len(set(normalized(n) for n in names)) != len(names):
            raise ValueError('Los nombres deben ser distintos y tener entre 1 y 64 caracteres.')
        if any(type(r['ends_at']) is not int or r['ends_at'] <= time.time() for r in data):
            raise ValueError('El plazo de una guerra ya venció. Abre /guerra para actualizarlo.')
    else:
        raise ValueError('Configuración desconocida.')
