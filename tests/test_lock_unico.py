import os
import automacao_legalone_completa as a


def test_lock_atomico_e_pid_reaproveitado(tmp_path, monkeypatch):
    monkeypatch.setattr(a, "LOCK_FILE", str(tmp_path / "x.lock"))
    assert a._adquirir_lock_unico()                       # 1a instancia pega
    monkeypatch.setattr(a, "_pid_vivo", lambda pid: True)
    assert not a._adquirir_lock_unico()                   # 2a, com a 1a viva: recusa
    monkeypatch.setattr(a, "_pid_vivo", lambda pid: False)  # PID morto/reaproveitado por outro programa
    assert a._adquirir_lock_unico()                       # assume o lock velho
    assert open(a.LOCK_FILE).read() == str(os.getpid())


def test_pid_vivo_so_conta_python(monkeypatch):
    saida = lambda nome: f'"{nome}","4312","Console","1","10.000 K"\n'
    monkeypatch.setattr(a.subprocess, "check_output", lambda *x, **k: saida("chrome.exe"))
    assert a._pid_vivo(4312) is False                     # PID reaproveitado por outro programa
    monkeypatch.setattr(a.subprocess, "check_output", lambda *x, **k: saida("python.exe"))
    assert a._pid_vivo(4312) is True
    monkeypatch.setattr(a.subprocess, "check_output", lambda *x, **k: "INFO: nenhuma tarefa\n")
    assert a._pid_vivo(4312) is False
