"""No upstream data, remote hosts, user settings or live AI credentials."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
from pathlib import Path
import threading
from unittest.mock import patch

import pytest
import zstandard

from desktop.backend import offline, quick, setup, transfer
from desktop.backend.test_offline import synthetic
from desktop.packaging import build_quick, preview_quick


@contextmanager
def serve(folder, handler=preview_quick.Handler):
    with preview_quick.PreviewServer(folder, handler=handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def make(tmp_path, monkeypatch, semantic=True):
    monkeypatch.setattr(quick, "BLOCK", 2048)
    config = synthetic(tmp_path, monkeypatch, semantic)
    folder = tmp_path / "ciphertext"
    access = tmp_path / "private" / quick.KEY_NAME
    with patch.object(offline, "qualify") as qualify:
        build_quick.create(config, folder, access, "https://storage.example/7.2", level=1)
        qualify.assert_called_once()
    return config, folder, access


def local_access(access, server):
    result = access.with_name("local.glrkey")
    build_quick.repoint(access, server.base + "/", result)
    return result


def manifest(folder, access):
    info = quick.read_access(access)
    data = quick.read_object(folder, info["catalog"])
    return quick.parse(quick.decrypt(bytes.fromhex(info["key"]), b"catalog", data))


@pytest.mark.parametrize(("has_model", "want_model"), [(True, True), (True, False), (False, False)])
def test_real_http_roundtrip_rebinds_only_allowed_files(tmp_path, monkeypatch, has_model, want_model, capsys):
    config, folder, access = make(tmp_path, monkeypatch, has_model)
    info = quick.read_access(access)
    files = manifest(folder, access)["files"]
    assert len(files[offline.CORPUS]["chunks"]) > 1
    for path in folder.iterdir():
        data = path.read_bytes()
        assert path.name == quick.digest(data) + quick.SUFFIX
        for marker in (b"fixture", b"do not transfer", b"synthetic model", b"artifact.sqlite",
                       info["key"].encode(), bytes.fromhex(info["key"]), str(tmp_path).encode()):
            assert marker not in data
    data = tmp_path / "本地资料 100%"
    with serve(folder) as server:
        ticket = local_access(access, server)
        expected = quick.digest(ticket.read_bytes())
        result = quick.install(ticket, data, want_model, expected=expected)
        wanted = offline.members(want_model)
        assert server.requests == 1 + sum(len(files[n]["chunks"]) for n in wanted)
        assert server.transferred == (info["catalog"]["size_bytes"] + info["basicBytes"]
                                      + (info["extraBytes"] if want_model else 0))
        assert server.resumes == 0
    assert result == quick.destination(data, want_model) / "runtime-config.json"
    assert offline.load_object(result) == offline.runtime_config(want_model)
    for name in wanted:
        assert (result.parent / name).read_bytes() == (config.parent / name).read_bytes()
    bindings = offline.load_object(result.parent / offline.runtime_config(want_model)["bindings"])
    assert all(Path(p).is_relative_to(result.parent) for p in bindings["artifacts"].values())
    assert (result.parent / "model-cache").exists() == want_model
    assert not (result.parent / "preferences.json").exists()
    assert not list(data.rglob("*.glrkey"))
    assert all(p.suffix in (quick.SUFFIX, "") for p in (data / quick.CACHE).iterdir())
    assert info["key"] not in capsys.readouterr().out
    with pytest.raises(ValueError, match="已有"):
        quick.install(ticket, data, want_model)


def test_cache_reuse_and_upgrade_only_request_selected_extra(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    info = quick.read_access(access)
    data = tmp_path / "inst"
    with serve(folder) as server:
        ticket = local_access(access, server)
        basic = quick.install(ticket, data, False)
        before = server.transferred
        full = quick.install(ticket, data, True)
        assert server.transferred - before == info["extraBytes"]
        assert basic.exists() and full.exists() and basic.parent != full.parent
        assert offline.load_object(basic)["profile"] == offline.LITERAL
        assert offline.load_object(full)["profile"] == offline.SEMANTIC


def test_reject_bad_ticket_before_network_or_write(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch, False)
    data = tmp_path / "inst"
    with serve(folder) as server:
        ticket = local_access(access, server)
        with pytest.raises(ValueError, match="已变更"):
            quick.install(ticket, data, False, expected="0" * 64)
        with pytest.raises(ValueError, match="关闭语义"):
            quick.install(ticket, data, True)
        assert server.requests == 0 and not data.exists()
        key = quick.read_access(ticket)
        ticket.write_bytes(quick.encode({**key, "key": "0" * 64}))
        with pytest.raises(ValueError, match="认证失败"):
            quick.install(ticket, data, False)
        assert server.requests == 1 and not list(data.glob(".quick-*"))


def test_publish_guard_and_repoint(tmp_path, monkeypatch):
    config = synthetic(tmp_path, monkeypatch, False)
    folder = tmp_path / "host"
    base = "https://example.test/data"
    with pytest.raises(ValueError, match="单独"):
        build_quick.create(config, folder, folder / quick.KEY_NAME, base)
    with pytest.raises(FileNotFoundError):
        build_quick.create(config, folder, tmp_path / quick.KEY_NAME, base)
    assert not folder.exists()
    folder.mkdir()
    (folder / ("a" * 64 + quick.SUFFIX)).write_bytes(b"fake")
    with pytest.raises(ValueError, match="单独"):
        build_quick.write_access(folder / quick.KEY_NAME, {})
    target = tmp_path / quick.KEY_NAME
    target.write_bytes(b"owner")
    with pytest.raises(ValueError):
        build_quick.write_access(target, {})
    assert target.read_bytes() == b"owner"


@pytest.mark.parametrize("base", [
    "http://not-local.example", "http://127.0.0.1.example", "http://localhost",
    "file:///C:/", "https://user:password@example.test", "https://example.test?key=x",
    "https://example.test/#key", "https://example.test:0", "https://example.test:65536",
    "https://example.test/../docs", "https://example.test/\\x", "https://example.test/%2f",
    "https://example.test/\nprivate", "https:///example.test", None,
])
def test_only_explicit_credential_free_origins(base):
    with pytest.raises(ValueError):
        quick.base_url(base)


def test_authenticated_manifest_refuses_unexpected_paths_and_sizes(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    catalog = manifest(folder, access)
    info = quick.read_access(access)
    files = catalog["files"]
    files["../../malicious.py"] = files.pop(offline.INDEX)
    with pytest.raises(ValueError):
        quick.validate_catalog(catalog, info)
    record = files[offline.INDEX] = files.pop("../../malicious.py")
    for bad in (0, True, -1, quick.MAX_TOTAL + 1):
        record["seal"]["size_bytes"] = bad
        with pytest.raises(ValueError):
            quick.validate_catalog(catalog, info)
    with pytest.raises(ValueError, match="重复"):
        quick.parse(b'{"base":1,"base":2}')


def test_wrong_slot_tag_length_and_trailing_frame_rejected(tmp_path):
    key = b"K" * 32
    aad = quick.block_id(offline.INDEX, 0)
    frame = zstandard.ZstdCompressor().compress(b"fake")
    item = build_quick.encrypt_object(tmp_path, key, aad, frame)
    raw = quick.read_object(tmp_path, item)
    for name, index, data, size in ((offline.BUNDLE, 0, raw, 4), (offline.INDEX, 1, raw, 4),
                                    (offline.INDEX, 0, raw[:-1], 4), (offline.INDEX, 0, raw, 3)):
        with pytest.raises(ValueError):
            quick.unpack_block(key, name, index, data, size)
    item = build_quick.encrypt_object(tmp_path, key, aad, frame + frame)
    with pytest.raises(ValueError):
        quick.unpack_block(key, offline.INDEX, 0, quick.read_object(tmp_path, item), 4)


def test_setup_verifies_only_after_install_and_guards_configuration(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    data = tmp_path / "inst"
    config = quick.destination(data, True) / "runtime-config.json"
    with serve(folder) as server, patch.object(setup, "verify") as verify:
        ticket = local_access(access, server)
        raw = dict(action="prepare", dataMode="quick", config=str(config), dataDir=str(data),
                   project=str(tmp_path), semantic=True, clients=[], accessFile=str(ticket),
                   accessHash=quick.digest(ticket.read_bytes()))
        for change in ({"config": str(tmp_path / "wrong")}, {"action": "configure"},
                       {"accessHash": None}, {"accessFile": "relative.glrkey"}):
            with pytest.raises(ValueError):
                setup.execute({**raw, **change})
        assert server.requests == 0
        with patch.object(offline, "available_headroom", return_value=1), pytest.raises(ValueError, match="空间"):
            setup.execute(raw)
        assert server.requests == 0
        verify.assert_not_called()
        assert setup.execute(raw)["config"] == str(config)
        verify.assert_called_once_with(config)
        assert not (tmp_path / ".codex").exists()


def test_cache_has_exclusive_lock_and_refuses_hardlinks(tmp_path):
    with transfer.exclusive_cache(tmp_path), pytest.raises(ValueError, match="另一安装"):
        with transfer.exclusive_cache(tmp_path):
            pytest.fail("second writer entered")
    path = tmp_path / "file"
    path.write_bytes(b"keep")
    alias = tmp_path / "alias"
    try:
        alias.hardlink_to(path)
    except OSError:
        pytest.skip("Filesystem does not support hardlinks")
    with pytest.raises(ValueError, match="链接"):
        transfer.regular(alias)


def test_bad_server_objects_never_activate_or_change_project(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    data = tmp_path / "inst"
    record = manifest(folder, access)["files"][offline.INDEX]["chunks"][0]
    path = folder / (record["sha256"] + quick.SUFFIX)
    path.write_bytes(b"!" * path.stat().st_size)
    with serve(folder) as server, patch.object(setup, "verify") as verify:
        ticket = local_access(access, server)
        raw = dict(action="prepare", dataMode="quick", config=str(quick.destination(data, True) / "runtime-config.json"),
                   dataDir=str(data), project=str(tmp_path), semantic=True, clients=["codex"],
                   accessFile=str(ticket), accessHash=quick.digest(ticket.read_bytes()), willConfigure=True)
        with pytest.raises(ValueError, match="校验未通过"):
            setup.execute(raw)
        verify.assert_not_called()
        assert not list(data.glob(".quick-*"))
        assert not quick.destination(data, True).exists() and not (tmp_path / ".codex").exists()


@pytest.mark.parametrize("behavior", ["partial", "ignore", "mismatch", "redirect", "broken-prefix", "dropped"])
def test_resume_and_strict_http(tmp_path, behavior):
    raw = bytes(range(256)) * 2048
    seal = {"size_bytes": len(raw), "sha256": quick.digest(raw)}
    remote = tmp_path / (seal["sha256"] + quick.SUFFIX)
    remote.write_bytes(raw)
    received = []

    class Probe(preview_quick.Handler):
        def do_GET(self):
            received.append(self.headers.get("Range"))
            assert "Authorization" not in self.headers and "Cookie" not in self.headers
            if behavior == "ignore":
                del self.headers["Range"]
            if behavior == "mismatch":
                self.send_response(206)
                self.send_header("Content-Range", "bytes 3-9/10")
            elif behavior == "redirect":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/secret")
            elif behavior == "dropped" and len(received) == 1:
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw[:262144])
                self.close_connection = True
                return
            else:
                return super().do_GET()
            self.send_header("Content-Length", "0")
            self.end_headers()

    cache = tmp_path / "cache"
    cache.mkdir()
    target = cache / remote.name
    if behavior != "dropped":
        target.with_suffix(quick.SUFFIX + ".part").write_bytes(
            b"bad" if behavior == "broken-prefix" else raw[:3])
    with serve(tmp_path, Probe) as server:
        if behavior in ("mismatch", "redirect"):
            with pytest.raises(ValueError):
                transfer.download(server.base, cache, [seal], "test")
            assert received == ["bytes=3-"] and not target.exists()
            return
        transfer.download(server.base, cache, [seal], "test")
        if behavior == "dropped":
            assert received == [None, "bytes=262144-"]
        elif behavior == "broken-prefix":
            assert received == ["bytes=3-", None]
        else:
            assert received == ["bytes=3-"]
        assert target.read_bytes() == raw
        if behavior == "partial":
            assert server.transferred == len(raw) - 3
        previous = len(received)
        transfer.download(server.base, cache, [seal], "test")
        assert len(received) == previous


def test_preview_origin_does_not_expose_private_files(tmp_path):
    (tmp_path / quick.KEY_NAME).write_bytes(b"secret")
    with serve(tmp_path) as server:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        try:
            for path in ("/", "/" + quick.KEY_NAME, "/../" + quick.KEY_NAME, "/private.glrchunk"):
                conn.request("GET", path)
                with conn.getresponse() as response:
                    assert response.status == 404
                    assert b"secret" not in response.read()
        finally:
            conn.close()


def test_download_phase_is_cancellable_and_activation_stays_offline(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    data = tmp_path / "new"
    config = quick.destination(data, True) / "runtime-config.json"
    with serve(folder) as server:
        ticket = local_access(access, server)
        raw = dict(action="download", dataMode="quick", config=str(config), semantic=True,
                   dataDir=str(data), project=str(tmp_path), clients=["codex"], willConfigure=True,
                   accessFile=str(ticket), accessHash=quick.digest(ticket.read_bytes()))
        with patch.object(setup, "verify") as verify:
            assert setup.execute(raw)["config"] == str(config)
            verify.assert_not_called()
        assert not config.parent.exists() and not list(data.glob(".quick-*"))
        assert not (tmp_path / ".codex").exists()
    with patch.object(http.client.HTTPConnection, "request", side_effect=AssertionError), \
            patch.object(setup, "verify") as verify:
        result = setup.execute({**raw, "action": "prepare", "cachedOnly": True})
        assert result["config"] == str(config) and config.exists()
        assert not (tmp_path / ".codex").exists()
        verify.assert_not_called()
        setup.execute({**raw, "action": "configure", "dataMode": "existing"})
        verify.assert_called_once_with(config)
        assert (tmp_path / ".codex/config.toml").exists()


def test_missing_cache_cannot_trigger_background_network(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    with serve(folder) as server:
        ticket = local_access(access, server)
        with pytest.raises(ValueError, match="缺失"):
            quick.install(ticket, tmp_path / "new", True, cached_only=True)
        assert server.requests == 0
    with pytest.raises(ValueError):
        setup.request(dict(action="download", dataMode="build"))


def test_host_audit_refuses_extra_files_or_damaged_objects(tmp_path, monkeypatch):
    _, folder, access = make(tmp_path, monkeypatch)
    build_quick.verify_output(folder, access)
    unexpected = folder / "unexpected.txt"
    unexpected.write_bytes(b"not an encrypted object")
    with pytest.raises(ValueError, match="多余"):
        build_quick.verify_output(folder, access)
    unexpected.rename(tmp_path / "quarantine")
    part = manifest(folder, access)["files"][offline.PROVENANCE]["chunks"][0]
    (folder / (part["sha256"] + quick.SUFFIX)).write_bytes(b"*" * part["size_bytes"])
    with pytest.raises(ValueError, match="变更"):
        build_quick.verify_output(folder, access)


def test_https_verifies_a_local_certificate_and_rejects_untrusted_origin(tmp_path, monkeypatch):
    import datetime as dt
    import ipaddress
    import ssl

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "GLR synthetic test")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=1)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
                           critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    pem = tmp_path / "test-cert.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private = tmp_path / "test-private.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem, private)
    remote = tmp_path / "origin"
    remote.mkdir()
    raw = b"fixture"
    obj = {"sha256": quick.digest(raw), "size_bytes": len(raw)}
    (remote / (obj["sha256"] + quick.SUFFIX)).write_bytes(raw)
    cache = tmp_path / "cache"
    cache.mkdir()
    with preview_quick.PreviewServer(remote) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
        thread.start()
        try:
            origin = server.base.replace("http:", "https:")
            with pytest.raises(ValueError, match="HTTPS"):
                transfer.download(origin, cache, [obj], "test")
            assert not server.requests
            monkeypatch.setenv("SSL_CERT_FILE", str(pem))
            transfer.download(origin, cache, [obj], "test")
            assert server.requests == 1
        finally:
            server.shutdown()
            thread.join()
