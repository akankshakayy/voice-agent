"""The guard that keeps data and secrets out of this public repo (deploy/check_commit.py)."""
import importlib.util
import pathlib

import pytest

spec = importlib.util.spec_from_file_location("check_commit", pathlib.Path(__file__).parents[1] / "deploy" / "check_commit.py")
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)
J = "".join                                             # the samples are put together here, so this file passes its own check


@pytest.mark.parametrize("line", [
    J(["call 98", "11402", "267"]), J(["+91 98", "114 02", "267"]), J(["'0", "98114", "02267'"]),
    J(["aadhaar 48", "21 7730 ", "1954"]), J(["pan: BQR", "PK72", "93L"]),
    J(["GROQ = 'gs", "k_", "a1B2" * 8, "'"]), J(["PASS", 'WORD="Blue', 'Tiger#91"']), J(["ssh", "pass -p Blue", "Tiger91 ssh x"]),
    J(["https://bob:Blue", "Tiger91@host/x"]), J(["Password: Blue", "Tiger#91"]), J(["-----BEGIN RSA PRIV", "ATE KEY-----"])])
def test_blocks(line):
    assert cc.look("f", line)


@pytest.mark.parametrize("line", [
    "phone 9876543210", "TST01004 9000000101", "password = os.environ['X']", "password: str = ''", "api_key=self.key", 'token = secrets.token_urlsafe(12)',
    "PASSWORD=...", "ts 1798387946.4102058", "id 20261224123456789", "total 25000"])
def test_lets_code_through(line):
    assert not cc.look("f", line), cc.look("f", line)


@pytest.mark.parametrize("path,stop", [("eko_agent.db", 1), ("data/x.json", 1), ("a/calls.csv", 1), ("x/y.ogg", 1), (".env", 1), (".env.local", 1), ("run.log", 1),
                                       ("exports/a.txt", 1), (".env.example", 0), ("app/db.py", 0), ("app/recordings.py", 0), ("docs/A.md", 0)])
def test_data_files(path, stop):
    assert bool(cc.DATA_FILE.search(path)) == bool(stop)
