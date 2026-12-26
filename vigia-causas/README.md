# Vigía de causas del Tribunal Ambiental (Windows)

Revisa cada 10 minutos las causas 401278, 401146 y 401120 y avisa por WhatsApp cuando aparece algo nuevo.
Corre en un computador en Chile porque el portal rechaza (403) las consultas desde la nube.

## Instalar

1. Activa CallMeBot desde tu WhatsApp siguiendo https://www.callmebot.com/blog/free-api-whatsapp-messages/ y guarda la clave.
2. Extrae el ZIP completo y abre `INSTALAR-WINDOWS.bat`. Si instala Python, ciérralo y ábrelo de nuevo al terminar.
3. Primero prueba el portal. Si no responde, se detiene sin programar nada.

Requiere Chrome o Edge, el computador encendido, sin suspender, y la sesión de Windows iniciada.

## Qué avisa

- Novedades en la página o en los datos que esta carga. Lo que solo se vea al abrir otra pestaña podría no detectarse.
- Tres revisiones seguidas con falla, y cuando se recupera. Si el computador está apagado no puede avisar:
  para notarlo está el mensaje diario opcional.

## Archivos y comandos

Todo queda en `%USERPROFILE%\vigia-causas`: `config.json` (teléfono y clave, no compartir), `vigia.log` y `diagnostico`.
Desde esa carpeta: `venv\Scripts\python vigia.py probar | configurar | mensaje | revisar | instalar | desinstalar`.
