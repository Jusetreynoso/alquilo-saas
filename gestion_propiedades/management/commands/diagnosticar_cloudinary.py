import os
from django.core.management.base import BaseCommand
from django.core.files.storage import default_storage
from gestion_propiedades.models import ReciboPago, LiquidacionPropietario


class Command(BaseCommand):
    help = 'Diagnostica la configuración activa de Cloudinary y revisa dónde están guardados los comprobantes.'

    def handle(self, *args, **options):
        import cloudinary
        import cloudinary.api

        cfg = cloudinary.config()
        backend = f"{default_storage.__class__.__module__}.{default_storage.__class__.__name__}"
        self.stdout.write("=== Diagnóstico de Almacenamiento Cloudinary ===")
        self.stdout.write(f"Backend activo: {backend}")
        self.stdout.write(f"CLOUDINARY_URL presente en env: {'Sí' if os.environ.get('CLOUDINARY_URL') else 'No'}")
        self.stdout.write(f"Cloud Name configurado: {cfg.cloud_name or '(vacío)'}")

        try:
            ping = cloudinary.api.ping()
            self.stdout.write(self.style.SUCCESS(f"Conexión Cloudinary ping: {ping}"))
            usage = cloudinary.api.usage()
            self.stdout.write(f"Recursos en nube: {usage.get('resources')} | Créditos usados: {usage.get('credits', {}).get('used_percent')}%")
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error conectando a Cloudinary: {e}"))

        rec_con_img = ReciboPago.objects.exclude(comprobante_imagen='').exclude(comprobante_imagen__isnull=True)
        liq_con_img = LiquidacionPropietario.objects.exclude(comprobante_pago='').exclude(comprobante_pago__isnull=True)
        self.stdout.write(f"ReciboPago con comprobante_imagen en BD: {rec_con_img.count()}")
        for r in rec_con_img.order_by('-id')[:10]:
            try:
                url = r.comprobante_imagen.url
            except Exception as err:
                url = f"ERROR: {err}"
            self.stdout.write(f"  - Recibo #{r.id} ({r.fecha_pago}): name={r.comprobante_imagen.name!r} -> url={url}")

        self.stdout.write(f"LiquidacionPropietario con comprobante_pago en BD: {liq_con_img.count()}")
        for l in liq_con_img.order_by('-id')[:10]:
            try:
                url = l.comprobante_pago.url
            except Exception as err:
                url = f"ERROR: {err}"
            self.stdout.write(f"  - Liquidación #{l.id} ({l.periodo_mes}/{l.periodo_anio}): name={l.comprobante_pago.name!r} -> url={url}")
