import os
import requests
from django.core.files.storage import default_storage
from gestion_propiedades.models import ReciboPago, LiquidacionPropietario


def _serializar_url_archivo(campo_archivo):
    """Obtiene la URL pública del FileField/ImageField sin lanzar excepciones."""
    if not campo_archivo:
        return None
    try:
        return campo_archivo.url
    except Exception as exc:
        return f"ERROR: {exc}"


def _verificar_url_remota(url):
    """Verifica con HEAD rápido si una URL pública de Cloudinary responde 200 o 404."""
    if not url or not str(url).startswith(('http://', 'https://')):
        return None
    try:
        resp = requests.head(url, timeout=2, allow_redirects=True)
        return resp.status_code
    except Exception:
        return None


def obtener_diagnostico_cloudinary(limite_bd=15, limite_nube=15, verificar_http=False):
    """
    Recopila el estado actual de Cloudinary, el backend activo de almacenamiento
    y los últimos comprobantes registrados en la base de datos.
    Nunca expone api_secret, api_key ni la cadena cruda de CLOUDINARY_URL.
    """
    import cloudinary
    import cloudinary.api

    cfg = cloudinary.config()
    backend = f"{default_storage.__class__.__module__}.{default_storage.__class__.__name__}"
    cloudinary_url_env = bool(os.environ.get('CLOUDINARY_URL'))
    cloud_name = getattr(cfg, 'cloud_name', None) or ''
    tiene_api_key = bool(getattr(cfg, 'api_key', None))
    tiene_api_secret = bool(getattr(cfg, 'api_secret', None))

    ping = None
    usage = None
    recursos_nube = []
    cloudinary_error = None

    try:
        ping = cloudinary.api.ping()
        raw_usage = cloudinary.api.usage() or {}
        credits = raw_usage.get('credits') or {}
        usage = {
            'plan': raw_usage.get('plan'),
            'resources': raw_usage.get('resources'),
            'derived_resources': raw_usage.get('derived_resources'),
            'credits_used_percent': credits.get('used_percent'),
            'credits_usage': credits.get('usage'),
            'credits_limit': credits.get('limit'),
            'last_updated': raw_usage.get('last_updated'),
        }

        recursos_tmp = []
        for res_type in ('image', 'raw'):
            try:
                resp = cloudinary.api.resources(
                    resource_type=res_type,
                    type='upload',
                    max_results=limite_nube,
                )
                for item in resp.get('resources', []):
                    recursos_tmp.append({
                        'public_id': item.get('public_id'),
                        'format': item.get('format') or res_type,
                        'resource_type': item.get('resource_type', res_type),
                        'created_at': item.get('created_at', ''),
                        'bytes': item.get('bytes', 0),
                        'secure_url': item.get('secure_url', ''),
                    })
            except Exception:
                pass

        recursos_tmp.sort(key=lambda r: r.get('created_at') or '', reverse=True)
        recursos_nube = recursos_tmp[:limite_nube]
    except Exception as exc:
        cloudinary_error = str(exc)

    recibos_qs = (
        ReciboPago.objects
        .exclude(comprobante_imagen='')
        .exclude(comprobante_imagen__isnull=True)
        .select_related('factura__contrato__propiedad__portafolio', 'factura__contrato__inquilino')
    )
    recibos_total = recibos_qs.count()
    recibos = []
    for r in recibos_qs.order_by('-id')[:limite_bd]:
        url = _serializar_url_archivo(r.comprobante_imagen)
        contrato = getattr(getattr(r, 'factura', None), 'contrato', None)
        propiedad = getattr(contrato, 'propiedad', None)
        portafolio = getattr(propiedad, 'portafolio', None)
        inquilino = getattr(contrato, 'inquilino', None)
        http_status = _verificar_url_remota(url) if verificar_http else None
        recibos.append({
            'id': r.id,
            'fecha_pago': r.fecha_pago,
            'portafolio': getattr(portafolio, 'nombre', '-'),
            'propiedad': getattr(propiedad, 'nombre_o_numero', '-'),
            'inquilino': getattr(inquilino, 'nombre', '-'),
            'name': r.comprobante_imagen.name,
            'url': url,
            'en_cloudinary': bool(url and 'res.cloudinary.com' in url),
            'http_status': http_status,
        })

    liq_qs = (
        LiquidacionPropietario.objects
        .exclude(comprobante_pago='')
        .exclude(comprobante_pago__isnull=True)
        .select_related('propietario_inmueble', 'propietario_inmueble__portafolio')
    )
    liquidaciones_total = liq_qs.count()
    liquidaciones = []
    for l in liq_qs.order_by('-id')[:limite_bd]:
        url = _serializar_url_archivo(l.comprobante_pago)
        prop_inm = getattr(l, 'propietario_inmueble', None)
        portafolio = getattr(prop_inm, 'portafolio', None)
        http_status = _verificar_url_remota(url) if verificar_http else None
        liquidaciones.append({
            'id': l.id,
            'periodo': f"{l.periodo_mes:02d}/{l.periodo_anio}",
            'portafolio': getattr(portafolio, 'nombre', '-'),
            'propietario': getattr(prop_inm, 'nombre', '-'),
            'name': l.comprobante_pago.name,
            'url': url,
            'en_cloudinary': bool(url and 'res.cloudinary.com' in url),
            'http_status': http_status,
        })

    return {
        'backend': backend,
        'es_cloudinary_backend': 'Cloudinary' in backend,
        'cloudinary_url_env': cloudinary_url_env,
        'cloud_name': cloud_name,
        'tiene_api_key': tiene_api_key,
        'tiene_api_secret': tiene_api_secret,
        'ping': ping,
        'usage': usage,
        'recursos_nube': recursos_nube,
        'cloudinary_error': cloudinary_error,
        'recibos_total': recibos_total,
        'recibos': recibos,
        'liquidaciones_total': liquidaciones_total,
        'liquidaciones': liquidaciones,
    }


def probar_subida_cloudinary():
    """
    Ejecuta una prueba controlada de escritura y borrado directo en Cloudinary
    usando un archivo raw temporal diminuto, para validar permisos y red desde
    el servidor web sin acceder a consola.
    """
    import cloudinary.uploader
    from django.core.files.base import ContentFile

    contenido = ContentFile(b'alquilo_diagnostico_cloudinary_ok')
    try:
        resultado = cloudinary.uploader.upload(
            contenido,
            resource_type='raw',
            folder='diagnostico_temporal',
            public_id='ping_alquilo_test',
            overwrite=True,
        )
        public_id = resultado.get('public_id')
        secure_url = resultado.get('secure_url')
        if public_id:
            try:
                cloudinary.uploader.destroy(public_id, resource_type='raw')
            except Exception:
                pass
        return {
            'ok': True,
            'mensaje': 'Subida y limpieza de prueba en Cloudinary completadas correctamente.',
            'public_id': public_id,
            'secure_url': secure_url,
        }
    except Exception as exc:
        return {
            'ok': False,
            'mensaje': f"Error al intentar subir archivo de prueba a Cloudinary: {exc}",
            'public_id': None,
            'secure_url': None,
        }
