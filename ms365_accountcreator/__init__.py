"""
ms365_accountcreator init file.
"""
import re
from os import environ
from pathlib import Path

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import MetaData
from werkzeug.middleware.proxy_fix import ProxyFix

from .babel import register_babel
from .config import coerce_value_to
from .logging import get_logging, init_logging

APP = Flask(__name__, instance_relative_config=True)  # type: Flask
APP.config['MODE'] = environ.get('MODE', 'PRODUCTION').upper()
if APP.config['MODE'] == 'PRODUCTION':
    APP.config.from_object('ms365_accountcreator.config.ProductionConfig')
elif APP.config['MODE'] == 'DEBUG':
    APP.config.from_object('ms365_accountcreator.config.DebugConfig')
elif APP.config['MODE'] == 'TEST':
    APP.config.from_object('ms365_accountcreator.config.TestingConfig')

APP.config.from_pyfile('/etc/ms365_accountcreator.conf', silent=True)
APP.config.from_pyfile('ms365_accountcreator.conf', silent=True)
if 'CONFIG_FILE' in environ:
    APP.config.from_pyfile(environ['CONFIG_FILE'], silent=APP.config['MODE'] != 'PRODUCTION')

ENV_VARS = [('SQLALCHEMY_DATABASE_URI', str), ('JWT_SECRET_KEY', str), ('REVERSE_PROXY_COUNT', int)]
for env_var, target_type in ENV_VARS:
    value = environ.get(env_var, APP.config.get(env_var))
    APP.config[env_var] = coerce_value_to(value, target_type)

for env_var in ('MAIL_SERVER_HOST', 'MAIL_SERVER_CA_FILE'):
    if env_var in environ:
        APP.config[env_var] = environ[env_var]


signing_key = APP.config['JWT_SECRET_KEY']
if not signing_key:
    raise ValueError("JWT_SECRET_KEY must be configured")
if APP.config['MODE'] == 'PRODUCTION':
    if len(signing_key.encode()) < 32 or not signing_key.strip():
        raise ValueError("JWT_SECRET_KEY must contain at least 32 bytes")
    if APP.config['SQLALCHEMY_DATABASE_URI'] in {'sqlite://', 'sqlite:///:memory:'}:
        raise ValueError("A persistent production database must be configured")
    eligibility = re.compile(APP.config['EMAIL_ADDRESS_FILTER'])
    if eligibility.fullmatch("signup@example.invalid"):
        raise ValueError("Production email eligibility must restrict the mailbox domain")
    try:
        with Path(APP.config['GRAPH_API_AUTH_PRIVKEY_PATH']).open('rb') as graph_key:
            if not graph_key.read(1):
                raise ValueError("The Graph certificate private key is empty")
    except OSError:
        raise ValueError("The Graph certificate private key is unreadable") from None
    if not APP.config['MAIL_SERVER_HOST'] or APP.config['MAIL_SERVER_SSL'] == APP.config['MAIL_SERVER_STARTTLS']:
        raise ValueError("A verified TLS SMTP relay must be configured")
    if APP.config['DEBUG_DONT_CONNECT_TO_API'] or APP.config['DEBUG_DONT_SEND_MAIL']:
        raise ValueError("Production requires Graph and SMTP")

init_logging(APP)

r_p_count = APP.config['REVERSE_PROXY_COUNT']
if r_p_count > 0:
    APP.wsgi_app = ProxyFix(APP.wsgi_app, x_for=r_p_count, x_host=r_p_count, x_port=r_p_count, x_prefix=r_p_count, x_proto=r_p_count)

APP_LOGGER = get_logging().APP_LOGGER

# Configure the database
DB: SQLAlchemy
DB = SQLAlchemy(APP, metadata=MetaData(naming_convention={
    'pk': 'pk_%(table_name)s',
    'fk': 'fk_%(table_name)s_%(column_0_name)s',
    'ix': 'ix_%(table_name)s_%(column_0_name)s',
    'uq': 'uq_%(table_name)s_%(column_0_name)s',
    'ck': 'ck_%(table_name)s_%(column_0_name)s',
}))

# Setup Babel translations
register_babel(APP)


# pylint: disable=C0413
from . import db_models

# pylint: disable=C0413
from .logic import Logic

LOGIC: Logic = Logic(APP.config)
# pylint: disable=C0413
from . import routes  # noqa: F401


@APP.get("/healthz")
def health():
    return "", 204


@APP.get("/readyz")
def ready():
    try:
        with DB.engine.connect() as connection:
            for model in (
                db_models.registered_email_address.RegisteredEmailAddress,
                db_models.signup.Signup,
                db_models.signup.SignupRateLimit,
            ):
                connection.execute(select(model).limit(0))
    except SQLAlchemyError:
        return "", 503
    return "", 204
