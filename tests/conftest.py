import os
import sqlite3

import pytest


@pytest.fixture(scope="session")
def application(tmp_path_factory):
    path = tmp_path_factory.mktemp("sqlite") / "database.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute(
            '''CREATE TABLE "RegisteredEmailAddress" (
                id INTEGER PRIMARY KEY, email VARCHAR(190), ms365_created BOOLEAN NOT NULL,
                timestamp INTEGER
            )'''
        )
        connection.execute(
            'INSERT INTO "RegisteredEmailAddress" VALUES (1, ?, 1, 100)',
            ("LEGACY@student.example.edu",),
        )
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("MODE", "TEST")
        environment.setenv("JWT_SECRET_KEY", "synthetic-test-signing-key-only-136")
        environment.setenv("SQLALCHEMY_DATABASE_URI", f"sqlite:///{path}")
        environment.delenv("CONFIG_FILE", raising=False)
        from ms365_accountcreator import APP, DB, LOGIC

        runner = APP.test_cli_runner()
        assert runner.invoke(args=["create_db"]).exit_code == 0
        assert runner.invoke(args=["create_db"]).exit_code == 0
        yield APP, DB, LOGIC
        with APP.app_context():
            DB.engine.dispose()


@pytest.fixture
def signup(application, monkeypatch):
    from dataclasses import dataclass
    from re import compile
    from types import SimpleNamespace
    from uuid import uuid4

    from sqlalchemy import delete

    from ms365_accountcreator.db_models.signup import Signup, SignupRateLimit
    from ms365_accountcreator.logic.graph_api import CreatedUser

    app, db, logic = application
    with app.app_context(), db.session.begin():
        db.session.execute(delete(Signup))
        db.session.execute(delete(SignupRateLimit))

    @dataclass
    class Trace:
        codes: list
        emails: list
        created: list
        provisioned: list
        deleted: list

    trace = Trace([], [], [], [], [])

    def create_user(first, last, password, *, request_id):
        user = CreatedUser(str(uuid4()), "student@example.edu")
        trace.created.append(user)
        return user

    monkeypatch.setattr(logic, "email_pattern", compile(r"[^@]+@student\.example\.edu"))
    monkeypatch.setattr(logic.email, "send_verification_code", lambda *args: trace.codes.append(args))
    monkeypatch.setattr(logic.email, "send_registration_email", lambda *args: trace.emails.append(args))
    monkeypatch.setattr(logic.graph_api, "create_user", create_user)
    monkeypatch.setattr(logic.graph_api, "provision_user", lambda user: trace.provisioned.append(user))
    monkeypatch.setattr(logic.graph_api, "delete_created_user", lambda object_id: trace.deleted.append(object_id))
    return SimpleNamespace(app=app, db=db, logic=logic, trace=trace, client=app.test_client())


@pytest.fixture
def email_address():
    return f"sample-{os.urandom(4).hex()}@student.example.edu"
