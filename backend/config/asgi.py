import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

# Plain HTTP for now. Phase 4 wraps this in a ProtocolTypeRouter for the
# ingestion-progress WebSocket.
application = get_asgi_application()
