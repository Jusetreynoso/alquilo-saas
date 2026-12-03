from django.core.management.base import BaseCommand
from gestion_propiedades.services.cloudinary_diagnostico_service import obtener_diagnostico_cloudinary


class Command(BaseCommand):
    help = 'Diagnostica la configuración activa de Cloudinary y revisa dónde están guardados los comprobantes.'

    def handle(self, *args, **options):
        info = obtener_diagnostico_cloudinary(limite_bd=10, limite_nube=10)

        self.stdout.write("=== Diagnóstico de Almacenamiento Cloudinary ===")
        self.stdout.write(f"Backend activo: {info['backend']}")
        self.stdout.write(f"CLOUDINARY_URL presente en env: {'Sí' if info['cloudinary_url_env'] else 'No'}")
        self.stdout.write(f"Cloud Name configurado: {info['cloud_name'] or '(vacío)'}")

        if info['cloudinary_error']:
            self.stdout.write(self.style.ERROR(f"Error conectando a Cloudinary: {info['cloudinary_error']}"))
        else:
            self.stdout.write(self.style.SUCCESS(f"Conexión Cloudinary ping: {info['ping']}"))
            usage = info['usage'] or {}
            self.stdout.write(
                f"Recursos en nube: {usage.get('resources')} | Créditos usados: {usage.get('credits_used_percent')}%"
            )

        self.stdout.write(f"ReciboPago con comprobante_imagen en BD: {info['recibos_total']}")
        for r in info['recibos']:
            self.stdout.write(f"  - Recibo #{r['id']} ({r['fecha_pago']}): name={r['name']!r} -> url={r['url']}")

        self.stdout.write(f"LiquidacionPropietario con comprobante_pago en BD: {info['liquidaciones_total']}")
        for l in info['liquidaciones']:
            self.stdout.write(f"  - Liquidación #{l['id']} ({l['periodo']}): name={l['name']!r} -> url={l['url']}")
