from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme


def obtener_url_segura(request, url, fallback=''):
    """Valida una URL de retorno contra el host y esquema actuales."""
    if not url or not isinstance(url, str):
        return fallback
    candidata = url.strip()
    if not candidata:
        return fallback
    if url_has_allowed_host_and_scheme(
        candidata,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidata
    return fallback


def redireccion_segura(request, fallback, url=None):
    """Redirige a `url` (o `next`/`HTTP_REFERER`) solo si es segura; de lo contrario usa `fallback`."""
    destino = url
    if destino is None:
        destino = (
            request.POST.get('next')
            or request.GET.get('next')
            or request.META.get('HTTP_REFERER')
        )
    destino_valido = obtener_url_segura(request, destino, fallback=None)
    if destino_valido:
        return redirect(destino_valido)
    return redirect(fallback)


def obtener_nombre_mes(mes_num):
    meses = {
        1: 'Enero', 2: 'Febrero', 3: 'Marzo', 4: 'Abril', 5: 'Mayo', 6: 'Junio',
        7: 'Julio', 8: 'Agosto', 9: 'Septiembre', 10: 'Octubre', 11: 'Noviembre', 12: 'Diciembre'
    }
    return meses.get(mes_num, '')