from app.engine.anonymizer import scrub_secrets

def test_scrub_direct_env_assignment() -> None:
    message = "Voici mes identifiants:\nPG_PASSWORD=supersecret123\nMerci de créer le pipeline."
    scrubbed, secrets = scrub_secrets(message)
    
    assert "supersecret123" not in scrubbed
    assert "PG_PASSWORD=${PG_PASSWORD}" in scrubbed
    assert secrets == {"PG_PASSWORD": "supersecret123"}

def test_scrub_uri_connection_string() -> None:
    message = "Utilise cette DB : postgresql://admin:MyPassW0rd!@localhost:5432/mydb"
    scrubbed, secrets = scrub_secrets(message)
    
    assert "MyPassW0rd!" not in scrubbed
    assert "postgresql://admin:${POSTGRESQL_PASSWORD}@localhost:5432/mydb" in scrubbed
    assert secrets == {"POSTGRESQL_PASSWORD": "MyPassW0rd!"}

def test_scrub_multiple_uris_same_type() -> None:
    message = (
        "Source: mysql://root:pass1@host1/db1\n"
        "Dest: mysql://root:pass2@host2/db2"
    )
    scrubbed, secrets = scrub_secrets(message)
    
    assert "pass1" not in scrubbed
    assert "pass2" not in scrubbed
    assert "mysql://root:${MYSQL_PASSWORD}@host1/db1" in scrubbed
    assert "mysql://root:${MYSQL_PASSWORD_2}@host2/db2" in scrubbed
    assert secrets == {
        "MYSQL_PASSWORD": "pass1",
        "MYSQL_PASSWORD_2": "pass2"
    }

def test_scrub_no_secrets() -> None:
    message = "Créer un pipeline basique depuis un fichier."
    scrubbed, secrets = scrub_secrets(message)
    assert scrubbed == message
    assert not secrets
