@echo off
REM Run once on a Windows PC that has Python 3.10+ installed. Produces dist\EnquiryFiller.exe
pip install pdfplumber playwright tkinterdnd2 pyinstaller || goto :err
pyinstaller --noconfirm --onefile --windowed --name EnquiryFiller --icon icon.ico --add-data "icon.ico;." --add-data "icon.png;." ^
  --collect-all playwright --collect-all tkinterdnd2 --collect-all pdfplumber --collect-all pdfminer ^
  app.py || goto :err
echo.
echo Done. Copy dist\EnquiryFiller.exe wherever you like.
pause
exit /b 0
:err
echo Build failed - see messages above.
pause
