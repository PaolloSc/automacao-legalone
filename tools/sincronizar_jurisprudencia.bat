@echo off
rem Semanal (Agendador de Tarefas do Windows): baixa o Livro de Jurisprudencia do TST (o site bloqueia o IP da VM)
rem e copia a base para a VM. A pagina de conferencia relê o arquivo sozinha, sem reiniciar.
set PYTHONUTF8=1
set LOG=%LOCALAPPDATA%\conferencia_jurisprudencia.log
cd /d C:\Users\paollo\Downloads\Codigo\pacote_automacao_legalone || exit /b 1
echo === %DATE% %TIME% >> "%LOG%"
C:\Users\paollo\Downloads\Codigo\venv_new\Scripts\python.exe tools\atualizar_jurisprudencia.py >> "%LOG%" 2>&1 || (echo ATUALIZADOR FALHOU >> "%LOG%" & exit /b 1)
set KEY=%USERPROFILE%\.oci\docuseal_vm_ssh
scp -i "%KEY%" -q docs\jurisprudencia\tst_consolidada.json ubuntu@163.176.156.169:/tmp/tst_consolidada.json >> "%LOG%" 2>&1 || (echo SCP FALHOU >> "%LOG%" & exit /b 1)
ssh -i "%KEY%" ubuntu@163.176.156.169 "tr -d '\r' < /tmp/tst_consolidada.json > /opt/conferencia/app/docs/jurisprudencia/.novo.json && mv /opt/conferencia/app/docs/jurisprudencia/.novo.json /opt/conferencia/app/docs/jurisprudencia/tst_consolidada.json && rm /tmp/tst_consolidada.json && echo VM atualizada" >> "%LOG%" 2>&1 || (echo SSH FALHOU >> "%LOG%" & exit /b 1)
