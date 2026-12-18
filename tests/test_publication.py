from scripts.public_check import invalid


def test_rejects_sensitive_files_before_push():
    for path in ["test.db", "run/.env.local", "a.key", "state/users", "pilot.csv", "data.sqlite3"]:
        assert invalid(path, b"")
    assert invalid("trace.txt", b"someuser@" + b"gmail.com")
    assert invalid("demo.txt", b"/Users/" + b"author/private")
    assert not invalid("src/reader.py", b"print('hello')")


def test_runtime_dependencies():
    from sklearn.ensemble import RandomForestClassifier
    import pyotp

    forest = RandomForestClassifier(n_estimators=5, random_state=224)
    forest.fit([[0], [1]], [0, 1])
    assert len(forest.predict([[0], [1]])) == 2
    assert len(pyotp.random_base32()) >= 32
