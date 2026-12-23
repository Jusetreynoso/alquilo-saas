from functools import wraps
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import redirect
from .models import AccesoPortafolio, PermisoUsuarioPortafolio, Portafolio

PERMISOS_CATALOGO = [
    {
        'codigo': 'quitar_mora',
        'campo': 'puede_quitar_mora',
        'nombre': 'Eliminar / Condonar Moras',
        'descripcion': 'Permite quitar o ajustar cargos por mora y recalcular abonos en facturas.',
        'default_admin': True,
        'default_asistente': False,
        'icono': '🚫',
    },
    {
        'codigo': 'editar_factura',
        'campo': 'puede_editar_factura',
        'nombre': 'Modificar / Eliminar Facturas',
        'descripcion': 'Acceso a la herramienta administrativa para editar montos, fechas, servicios, moras, pagos o eliminar facturas.',
        'default_admin': False,
        'default_asistente': False,
        'icono': '🛠️',
    },
    {
        'codigo': 'crear_factura_manual',
        'campo': 'puede_crear_factura_manual',
        'nombre': 'Crear Facturas Manuales',
        'descripcion': 'Permite emitir facturas manuales o históricas fuera del ciclo automático.',
        'default_admin': False,
        'default_asistente': False,
        'icono': '➕',
    },
    {
        'codigo': 'generar_facturas_masivas',
        'campo': 'puede_generar_facturas_masivas',
        'nombre': 'Generar Facturas Masivas',
        'descripcion': 'Permite ejecutar manualmente la generación masiva de facturas del portafolio.',
        'default_admin': False,
        'default_asistente': False,
        'icono': '⚡',
    },
    {
        'codigo': 'prorratear_factura',
        'campo': 'puede_prorratear_factura',
        'nombre': 'Prorratear Factura Inicial',
        'descripcion': 'Permite ajustar o exonerar el monto de la primera factura de un contrato nuevo.',
        'default_admin': True,
        'default_asistente': False,
        'icono': '🌟',
    },
    {
        'codigo': 'crear_propiedad',
        'campo': 'puede_crear_propiedad',
        'nombre': 'Crear Propiedades',
        'descripcion': 'Permite registrar nuevas propiedades/inmuebles en el portafolio.',
        'default_admin': True,
        'default_asistente': False,
        'icono': '🏢',
    },
    {
        'codigo': 'gestionar_equipo',
        'campo': 'puede_gestionar_equipo',
        'nombre': 'Gestionar Equipo (Asistentes)',
        'descripcion': 'Permite ver, invitar y eliminar asistentes del portafolio.',
        'default_admin': True,
        'default_asistente': False,
        'icono': '👥',
    },
    {
        'codigo': 'recalcular_liquidaciones',
        'campo': 'puede_recalcular_liquidaciones',
        'nombre': 'Recálculo de Mora y Liquidaciones',
        'descripcion': 'Permite simular, aplicar, ocultar o revertir recálculos de liquidaciones a propietarios.',
        'default_admin': True,
        'default_asistente': False,
        'icono': '🔄',
    },
]

PERMISOS_MAP = {p['codigo']: p for p in PERMISOS_CATALOGO}


def es_admin_o_dueno_portafolio(user, portafolio):
    """Retorna True si el usuario es superuser, propietario del portafolio o AccesoPortafolio ADMINISTRADOR."""
    if not user or not user.is_authenticated or not portafolio:
        return False
    if user.is_superuser:
        return True
    if portafolio.propietario_id == user.id:
        return True
    return AccesoPortafolio.objects.filter(
        portafolio=portafolio,
        usuario=user,
        rol='ADMINISTRADOR',
    ).exists()


def usuario_tiene_acceso_portafolio(user, portafolio):
    """Retorna True si el usuario tiene acceso al portafolio (dueño, admin o asistente)."""
    if not user or not user.is_authenticated or not portafolio:
        return False
    if user.is_superuser:
        return True
    if portafolio.propietario_id == user.id:
        return True
    return AccesoPortafolio.objects.filter(
        portafolio=portafolio,
        usuario=user,
    ).exists()


def obtener_permiso_default(user, portafolio, codigo_permiso):
    """Retorna el valor booleano por defecto del permiso según el rol en el portafolio."""
    perm_def = PERMISOS_MAP.get(codigo_permiso)
    if not perm_def:
        return False
    if es_admin_o_dueno_portafolio(user, portafolio):
        return perm_def['default_admin']
    return perm_def['default_asistente']


def usuario_tiene_permiso(user, portafolio, codigo_permiso, permiso_obj=None):
    """
    Evalúa si `user` tiene el permiso `codigo_permiso` en `portafolio`.
    El Superusuario siempre tiene todos los permisos.
    Si existe un registro PermisoUsuarioPortafolio con valor explícito (True/False),
    prevalece sobre el valor por defecto del rol.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not portafolio:
        return False

    perm_def = PERMISOS_MAP.get(codigo_permiso)
    if not perm_def:
        return False

    if not usuario_tiene_acceso_portafolio(user, portafolio):
        return False

    if permiso_obj is None:
        permiso_obj = PermisoUsuarioPortafolio.objects.filter(
            portafolio=portafolio,
            usuario=user,
        ).first()

    if permiso_obj is not None:
        valor = getattr(permiso_obj, perm_def['campo'], None)
        if valor is not None:
            return bool(valor)

    return obtener_permiso_default(user, portafolio, codigo_permiso)


def mapa_permisos_portafolio(user, portafolio):
    """Retorna dict {codigo_permiso: bool} para un usuario en un portafolio dado."""
    if not user or not user.is_authenticated or not portafolio:
        return {p['codigo']: False for p in PERMISOS_CATALOGO}
    if user.is_superuser:
        return {p['codigo']: True for p in PERMISOS_CATALOGO}

    permiso_obj = PermisoUsuarioPortafolio.objects.filter(
        portafolio=portafolio,
        usuario=user,
    ).first()
    return {
        p['codigo']: usuario_tiene_permiso(user, portafolio, p['codigo'], permiso_obj=permiso_obj)
        for p in PERMISOS_CATALOGO
    }


def portafolios_del_usuario(user):
    """Retorna queryset de portafolios a los que el usuario tiene acceso."""
    if not user or not user.is_authenticated:
        return Portafolio.objects.none()
    if user.is_superuser:
        return Portafolio.objects.all().order_by('nombre')
    return Portafolio.objects.filter(
        Q(propietario=user) | Q(accesos__usuario=user)
    ).distinct().order_by('nombre')


def portafolios_con_permiso(user, codigo_permiso):
    """Retorna lista de Portafolio donde `user` tiene `codigo_permiso`."""
    if not user or not user.is_authenticated:
        return []
    if user.is_superuser:
        return list(Portafolio.objects.all().order_by('nombre'))
    portafolios = list(portafolios_del_usuario(user))
    if not portafolios:
        return []
    permisos_por_port = {
        p.portafolio_id: p
        for p in PermisoUsuarioPortafolio.objects.filter(
            usuario=user,
            portafolio__in=portafolios,
        )
    }
    return [
        port for port in portafolios
        if usuario_tiene_permiso(user, port, codigo_permiso, permiso_obj=permisos_por_port.get(port.id))
    ]


def usuario_tiene_permiso_en_algun_portafolio(user, codigo_permiso):
    """Retorna True si el usuario tiene el permiso en al menos un portafolio."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return len(portafolios_con_permiso(user, codigo_permiso)) > 0


def propietario_requerido(view_func):
    """
    Escudo B2B: Solo los usuarios que sean 'Propietarios' de al menos un portafolio
    pueden acceder a esta vista. Bloquea el paso a los 'Asistentes'.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if request.user.is_superuser:
            return view_func(request, *args, **kwargs)
        if not Portafolio.objects.filter(propietario=request.user).exists():
            messages.error(request, "Acción denegada. Solo el Administrador de la cuenta puede acceder a esta área.")
            return redirect('dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def permiso_requerido(codigo_permiso, mensaje_error=None, redirect_to='dashboard'):
    """
    Decorador RBAC granular: verifica que el usuario tenga `codigo_permiso`
    en al menos uno de sus portafolios (o sea superusuario).
    """
    def _decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)
            if not usuario_tiene_permiso_en_algun_portafolio(request.user, codigo_permiso):
                perm_def = PERMISOS_MAP.get(codigo_permiso)
                nombre_perm = perm_def['nombre'] if perm_def else codigo_permiso
                msg = mensaje_error or f"Acceso restringido. No tienes permiso para '{nombre_perm}'."
                messages.error(request, msg)
                return redirect(redirect_to)
            return view_func(request, *args, **kwargs)
        return _wrapped_view
    return _decorator
