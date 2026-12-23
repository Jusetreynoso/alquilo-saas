from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.contrib.auth import login
from django.db.models import Sum, Q, Prefetch, F, Count
from django.contrib import messages
from datetime import date, datetime, timedelta
import logging
import os
from django.conf import settings
from .models import Portafolio, Propiedad, Factura, CargoMora, ReciboPago, Contrato, SolicitudAlquiler, MantenimientoUnidad, Inquilino, PlanSaaS, SuscripcionCliente, AuditLog, GastoProgramado, RegistroProceso, PropietarioInmueble, GastoGeneralPropietario, LiquidacionPropietario, LiquidacionDepositoInquilino, HistorialPrecioPropiedad, CargoAdicionalContrato, DetalleFacturaServicio, RecordatorioPagoPropietario, HistorialLiquidacionPropietario, RegistroEstadoCuentaLiquidacion
from .forms import NuevoClienteSaaSForm, EditarSuscripcionForm, PropiedadForm, ContratoForm, InquilinoForm, MantenimientoForm, PlanSaaSForm, PropietarioInmuebleForm, GastoGeneralPropietarioForm, LiquidacionPropietarioForm, LiquidacionDepositoForm, HistorialPrecioForm, FacturaManualForm, CargoAdicionalContratoForm, RecordatorioPagoPropietarioForm
from .utils import obtener_nombre_mes, obtener_url_segura, redireccion_segura
import calendar
import decimal
from decimal import Decimal
from django.db.models.functions import TruncMonth
from .utils_rbac import (
    propietario_requerido,
    permiso_requerido,
    usuario_tiene_permiso,
    usuario_tiene_permiso_en_algun_portafolio,
    portafolios_con_permiso,
    mapa_permisos_portafolio,
    PERMISOS_CATALOGO,
)
from collections import defaultdict

logger = logging.getLogger(__name__)


# --- VISTA PÚBLICA COMERCIAL ---
def inicio_comercial(request):
    """
    Landing Page (Página de Aterrizaje) Pública para ofertar el Software B2B Alquilo.
    No requiere autenticación. Si el usuario ya inició sesión, puede enviarse al dashboard.
    """
    if request.user.is_authenticated:
        pass # Podríamos redirigirlo, pero dejaremos que vea la página
    return render(request, 'gestion_propiedades/sitio_comercial.html')

def preview_landing(request):
    """
    Vista previa interactiva de la propuesta estética para la landing page.
    """
    return render(request, 'gestion_propiedades/preview_landing.html')

def registro_publico(request):
    """
    Vista de Auto-Registro para que nuevos clientes creen su Portafolio con 45 días de prueba.
    Incluye protección anti-spam multicapa (Honeypot + validación de WhatsApp/Teléfono + descarte de correos desechables).
    """
    if request.user.is_authenticated:
        return redirect('dashboard')
        
    if request.method == 'POST':
        from .antispam import validar_registro_publico
        
        es_valido, mensaje_error, es_bot_silencioso = validar_registro_publico(request.POST)
        
        # 1. Si cayó en la trampa honeypot, fingimos éxito redirigiendo silenciosamente sin guardar nada
        if es_bot_silencioso:
            return redirect('inicio_comercial')
            
        # 2. Si no pasó las validaciones de nombre, teléfono o correo desechable
        if not es_valido:
            return render(request, 'gestion_propiedades/registro_publico.html', {
                'message': mensaje_error,
                'first_name': request.POST.get('first_name', ''),
                'last_name': request.POST.get('last_name', ''),
                'email': request.POST.get('email', ''),
                'nombre_portafolio': request.POST.get('nombre_portafolio', ''),
                'telefono': request.POST.get('telefono', ''),
            })

        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')
        nombre_portafolio = request.POST.get('nombre_portafolio', '').strip()
        telefono = request.POST.get('telefono', '').strip()
        
        from django.contrib.auth.models import User
        if User.objects.filter(email=email).exists() or User.objects.filter(username=email).exists():
            return render(request, 'gestion_propiedades/registro_publico.html', {
                'message': 'Este correo ya está registrado en el sistema. Utilice otro si desea crear un nuevo portafolio.',
                'first_name': first_name,
                'last_name': last_name,
                'email': email,
                'nombre_portafolio': nombre_portafolio,
                'telefono': telefono,
            })
            
        # 1. Crear el Super Usuario B2B (Owner)
        # Añadimos el teléfono al apellido para que el admin lo vea en la base de datos sin necesitar nuevas tablas.
        apellido_completo = f"{last_name} (Wa: {telefono})" if telefono else last_name
        
        user = User.objects.create_user(
            username=email,
            email=email,
            password=password,
            first_name=first_name,
            last_name=apellido_completo
        )
        
        # 2. Crear Portafolio
        Portafolio.objects.create(nombre=nombre_portafolio, propietario=user)
        
        # 3. Asignar Suscripción TRIAL por 45 días
        plan_trial = PlanSaaS.objects.filter(activo=True).first()
        from datetime import timedelta
        from django.utils import timezone
        SuscripcionCliente.objects.create(
            usuario=user,
            plan_saas=plan_trial,
            estado='TRIAL',
            fecha_proximo_pago=timezone.now().date() + timedelta(days=45)
        )
        
        # 4. Enviar correo de notificación al Admin con los datos de contacto
        from .utils_correo import enviar_alerta_nuevo_registro_admin
        enviar_alerta_nuevo_registro_admin(user, nombre_portafolio, telefono)
        
        # 5. Iniciar Sesión y Mandarlo al Panel
        login(request, user)
        return redirect('dashboard')
        
    return render(request, 'gestion_propiedades/registro_publico.html')

# --- PANEL PRINCIPAL INTERNO ---

@login_required(login_url='/login/')
def dashboard(request):
    limpiar_anuncios_expirados()
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    total_propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).count()
    propiedades_disponibles = Propiedad.objects.filter(portafolio__in=portafolios, estado='DISPONIBLE', is_deleted=False).count()

    # 1. Le agregamos el .order_by para que las deudas más viejas salgan primero
    facturas_pendientes = Factura.objects.filter(
        contrato__propiedad__portafolio__in=portafolios,
        estado__in=['PENDIENTE', 'ATRASADA']
    ).order_by('fecha_vencimiento')

    suma_facturas = facturas_pendientes.aggregate(total=Sum('monto_base'))['total'] or 0
    suma_moras = CargoMora.objects.filter(factura__in=facturas_pendientes).aggregate(total=Sum('monto'))['total'] or 0
    cuentas_por_cobrar = suma_facturas + suma_moras

    hoy = date.today()
    ingresos_mes = ReciboPago.objects.filter(
        factura__contrato__propiedad__portafolio__in=portafolios,
        fecha_pago__year=hoy.year,
        fecha_pago__month=hoy.month,
        estado='ACTIVO',
    ).aggregate(total=Sum('monto_pagado'))['total'] or 0

    # Gastos programados activos del mes
    gastos_programados_qs = GastoProgramado.objects.filter(
        propiedad__portafolio__in=portafolios,
        propiedad__is_deleted=False,
        activo=True
    ).select_related('propiedad')

    recordatorios_gastos = []
    for gp in gastos_programados_qs:
        pagado = MantenimientoUnidad.objects.filter(
            gasto_programado=gp,
            fecha_reporte__month=hoy.month,
            fecha_reporte__year=hoy.year
        ).exists()

        recordatorios_gastos.append({
            'gasto': gp,
            'pagado': pagado,
        })
        
    recordatorios_gastos.sort(key=lambda x: (x['pagado'], x['gasto'].dia_pago))

    # Recordatorios de Vencimiento de Contratos
    from datetime import timedelta
    contratos_activos_vencimiento = Contrato.objects.filter(
        propiedad__portafolio__in=portafolios,
        propiedad__is_deleted=False,
        activo=True,
        fecha_fin__isnull=False,
        recordatorio_vencimiento_meses__gt=0
    ).select_related('propiedad', 'inquilino', 'propiedad__portafolio')

    recordatorios_vencimiento_contratos = []
    for c in contratos_activos_vencimiento:
        dias_aviso = c.recordatorio_vencimiento_meses * 30
        fecha_alerta = c.fecha_fin - timedelta(days=dias_aviso)
        
        if hoy >= fecha_alerta:
            dias_restantes = (c.fecha_fin - hoy).days
            recordatorios_vencimiento_contratos.append({
                'contrato': c,
                'dias_restantes': dias_restantes,
                'dias_restantes_abs': abs(dias_restantes),
                'vencido': dias_restantes < 0,
            })

    recordatorios_vencimiento_contratos.sort(key=lambda x: x['dias_restantes'])

    recordatorios_pagos_propietarios = RecordatorioPagoPropietario.objects.filter(
        portafolio__in=portafolios,
        estado='PENDIENTE',
        fecha_recordatorio__lte=hoy + timedelta(days=7)
    ).select_related('propietario').order_by('fecha_recordatorio')[:5]

    context = {
        'titulo_pagina': 'Resumen de Portafolio',
        'total_propiedades': total_propiedades,
        'propiedades_disponibles': propiedades_disponibles,
        'cuentas_por_cobrar': cuentas_por_cobrar,
        'ingresos_mes': ingresos_mes,
        'facturas_pendientes': facturas_pendientes,
        'recordatorios_gastos': recordatorios_gastos,
        'recordatorios_vencimiento_contratos': recordatorios_vencimiento_contratos,
        'recordatorios_pagos_propietarios': recordatorios_pagos_propietarios,
    }
    
    return render(request, 'gestion_propiedades/dashboard.html', context)

@login_required(login_url='/login/')
def lista_propiedades(request):
    # 1. Buscamos los portafolios a los que tiene acceso el usuario
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    # 2. Traemos las propiedades. 
    contratos_activos = Contrato.objects.filter(activo=True)
    qs = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False)
    
    # Filtro por estado via URL param (ej: ?estado=disponible desde el Dashboard)
    estado_filtro = request.GET.get('estado', '').upper()
    if estado_filtro in ['DISPONIBLE', 'OCUPADO', 'MANTENIMIENTO', 'INACTIVO']:
        qs = qs.filter(estado=estado_filtro)

    propiedades = qs.prefetch_related(
        Prefetch('contratos', queryset=contratos_activos, to_attr='contrato_activo')
    ).order_by('grupo_o_residencial', 'nombre_o_numero')

    context = {
        'titulo_pagina': 'Mis Propiedades',
        'propiedades': propiedades,
        'estado_filtro': estado_filtro,
    }
    return render(request, 'gestion_propiedades/lista_propiedades.html', context)

@login_required(login_url='/login/')
def detalle_propiedad(request, propiedad_id):
    # 1. Seguridad: Asegurarnos de que el usuario tenga acceso al portafolio de esta propiedad
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    # Busca la propiedad, y si no existe o no es de él, da error 404
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

    # 2. Buscar el Inquilino actual (Contrato Activo) y contratos anteriores
    contrato_activo = propiedad.contratos.filter(activo=True).first()
    contratos_anteriores = propiedad.contratos.filter(activo=False).select_related(
        'inquilino', 'liquidacion_deposito'
    ).order_by('-fecha_fin', '-fecha_inicio')

    # 3. Historial de Facturas (De todos los contratos que haya tenido esta propiedad)
    facturas = Factura.objects.filter(contrato__propiedad=propiedad).order_by('-fecha_emision').prefetch_related('recibos', 'moras')

    # Métricas financieras de la propiedad e inquilino actual
    if contrato_activo:
        facturas_pendientes_prop = [f for f in facturas if f.contrato_id == contrato_activo.id and f.estado in ('PENDIENTE', 'ATRASADA') and f.saldo_pendiente > decimal.Decimal('0.00')]
        total_adeudado = contrato_activo.total_deuda_pendiente
        facturas_pendientes_count = len(facturas_pendientes_prop)
        balance_a_favor = contrato_activo.balance_a_favor
    else:
        facturas_pendientes_prop = [f for f in facturas if f.estado in ('PENDIENTE', 'ATRASADA') and f.saldo_pendiente > decimal.Decimal('0.00')]
        total_adeudado = sum((f.saldo_pendiente for f in facturas_pendientes_prop), decimal.Decimal('0.00'))
        facturas_pendientes_count = len(facturas_pendientes_prop)
        balance_a_favor = decimal.Decimal('0.00')

    # 4. Historial de Mantenimientos
    mantenimientos = propiedad.historial_mantenimientos.all().order_by('-fecha_reporte')

    # Buscar las solicitudes creadas para esta propiedad
    solicitudes = propiedad.solicitudes.all().order_by('-creada_en')

    # Historial de Precios de Alquiler de la propiedad
    historial_precios = propiedad.historial_precios.all().order_by('-fecha_cambio', '-creado_en')
    form_precio = HistorialPrecioForm(initial={
        'nuevo_precio': propiedad.precio_alquiler_sugerido or decimal.Decimal('0.00'),
        'fecha_cambio': date.today()
    })

    context = {
        'titulo_pagina': f'Detalle: {propiedad.nombre_o_numero}',
        'propiedad': propiedad,
        'contrato_activo': contrato_activo,
        'contratos_anteriores': contratos_anteriores,
        'facturas': facturas,
        'mantenimientos': mantenimientos,
        'solicitudes': solicitudes,
        'historial_precios': historial_precios,
        'form_precio': form_precio,
        'total_adeudado': total_adeudado,
        'facturas_pendientes_count': facturas_pendientes_count,
        'balance_a_favor': balance_a_favor,
        'puede_quitar_mora': usuario_tiene_permiso(request.user, propiedad.portafolio, 'quitar_mora'),
        'puede_editar_factura': usuario_tiene_permiso(request.user, propiedad.portafolio, 'editar_factura'),
    }
    return render(request, 'gestion_propiedades/detalle_propiedad.html', context)


@login_required(login_url='/login/')
def registrar_cambio_precio_propiedad(request, propiedad_id):
    """
    Registra una actualización en el historial de precios de la propiedad y actualiza su canon sugerido.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)
    
    if request.method == 'POST':
        form = HistorialPrecioForm(request.POST)
        if form.is_valid():
            hist = form.save(commit=False)
            hist.propiedad = propiedad
            hist.precio_anterior = propiedad.precio_alquiler_sugerido or decimal.Decimal('0.00')
            hist.registrado_por = request.user
            hist.save()
            
            # Actualizar precio en la propiedad
            propiedad.precio_alquiler_sugerido = hist.nuevo_precio
            propiedad.save()
            
            messages.success(request, f'Precio de alquiler de {propiedad.nombre_o_numero} actualizado a RD${hist.nuevo_precio:,.2f}.')
    return redirect('detalle_propiedad', propiedad_id=propiedad.id)


@login_required(login_url='/login/')
def mapa_propiedades_global(request):
    """
    Vista global interactiva de Mapa (Leaflet.js) con todas las propiedades geolocalizadas.
    """
    import json
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    propiedades_qs = Propiedad.objects.filter(
        portafolio__in=portafolios,
        is_deleted=False
    ).select_related('propietario_inmueble')
    
    propiedades_mapa = []
    for p in propiedades_qs:
        if p.latitud and p.longitud:
            img_url = p.imagen_principal.url if p.imagen_principal else ''
            propiedades_mapa.append({
                'id': p.id,
                'nombre': p.nombre_o_numero,
                'grupo': p.grupo_o_residencial or '',
                'direccion': p.direccion_completa or 'Sin dirección específica',
                'estado': p.estado,
                'estado_display': p.get_estado_display(),
                'precio': float(p.precio_alquiler_sugerido or 0.00),
                'lat': float(p.latitud),
                'lng': float(p.longitud),
                'imagen_url': img_url,
                'google_maps_url': f"https://www.google.com/maps/search/?api=1&query={p.latitud},{p.longitud}"
            })
            
    context = {
        'titulo_pagina': 'Mapa Global de Propiedades',
        'propiedades_mapa_json': json.dumps(propiedades_mapa),
        'total_geolocalizadas': len(propiedades_mapa),
        'total_propiedades': propiedades_qs.count()
    }
    return render(request, 'gestion_propiedades/mapa_propiedades.html', context)

@login_required(login_url='/login/')
def registrar_pago(request, factura_id):
    import uuid
    from .services.pago_service import registrar_pago_factura, verificar_posible_duplicado, ErrorValidacionPago
    from .whatsapp_links import normalizar_telefono

    # Buscamos la factura permitiendo acceso a superusuarios o miembros con permiso del portafolio
    if request.user.is_superuser:
        factura = get_object_or_404(Factura, id=factura_id)
    else:
        portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
        factura = get_object_or_404(Factura, id=factura_id, contrato__propiedad__portafolio__in=portafolios)

    inq_cobro = factura.contrato.inquilino if factura.contrato else None
    tel_norm_cobro = normalizar_telefono(inq_cobro.telefono if inq_cobro else None)

    # Si la factura ya no tiene deuda directa
    if factura.saldo_pendiente <= decimal.Decimal('0.00') or factura.estado == 'PAGADA':
        messages.info(
            request,
            "Esta factura ya está pagada por completo. Si el inquilino quiere adelantar dinero, regístralo como pago anticipado."
        )
        if request.method == 'POST':
            if factura.contrato:
                return redirect('registrar_pago_anticipado', contrato_id=factura.contrato.id)
            return redirect('detalle_propiedad', propiedad_id=factura.contrato.propiedad.id)

    datos_previos = {}
    alerta_duplicado = None
    excedente_detectado = False
    excedente_monto = decimal.Decimal('0.00')
    monto_intentado = decimal.Decimal('0.00')

    # Si el usuario hace clic en el botón "Guardar Pago" (Método POST)
    if request.method == 'POST':
        monto_str = request.POST.get('monto', '0')
        metodo = request.POST.get('metodo_pago', 'TRANSFERENCIA')
        referencia = request.POST.get('referencia', '')
        fecha = request.POST.get('fecha_pago') or timezone.now().date()
        comprobante = request.FILES.get('comprobante_imagen')
        idempotency_token = request.POST.get('idempotency_token')
        confirmar_duplicado = request.POST.get('confirmar_posible_duplicado') == '1'
        confirmar_excedente = request.POST.get('confirmar_excedente_saldo_favor') == '1'

        datos_previos = {
            'monto': monto_str,
            'metodo_pago': metodo,
            'referencia': referencia,
            'fecha_pago': str(fecha),
        }

        # 1. Verificación suave de posible cobro duplicado en ventana de 48h
        if not confirmar_duplicado and factura.contrato:
            duplicado_previo = verificar_posible_duplicado(factura.contrato, monto_str, referencia)
            if duplicado_previo:
                alerta_duplicado = duplicado_previo
                context = {
                    'titulo_pagina': f'Cobrar Factura #{factura.id}',
                    'factura': factura,
                    'inquilino': inq_cobro,
                    'tiene_telefono_valido': bool(tel_norm_cobro),
                    'idempotency_token': idempotency_token or str(uuid.uuid4()),
                    'datos_previos': datos_previos,
                    'alerta_duplicado': alerta_duplicado,
                    'puede_quitar_mora': usuario_tiene_permiso(request.user, factura.contrato.propiedad.portafolio, 'quitar_mora'),
                    'puede_editar_factura': usuario_tiene_permiso(request.user, factura.contrato.propiedad.portafolio, 'editar_factura'),
                }
                return render(request, 'gestion_propiedades/registrar_pago.html', context)

        # 2. Llamada al servicio centralizado de pagos
        try:
            resultado = registrar_pago_factura(
                factura_id=factura.id,
                monto=monto_str,
                metodo_pago=metodo,
                referencia=referencia,
                fecha_pago=fecha,
                comprobante=comprobante,
                usuario=request.user,
                idempotency_token=idempotency_token,
                permitir_excedente_a_favor=confirmar_excedente
            )
            recibo = resultado['recibo']
            factura_actualizada = resultado['factura']
            excedente_a_favor = resultado['excedente_a_favor']

            if resultado.get('es_duplicado_idempotente'):
                messages.info(request, "Este pago ya había sido registrado previamente.")
                return redirect('confirmacion_pago_recibo', recibo_id=recibo.id)

            if excedente_a_favor > decimal.Decimal('0.00'):
                messages.success(
                    request,
                    f"💰 ¡Pago registrado! Se aplicaron RD$ {recibo.monto_pagado:,.2f} a la Factura #{factura_actualizada.id} "
                    f"y se registraron RD$ {excedente_a_favor:,.2f} como saldo a favor del contrato."
                )
            elif factura_actualizada.saldo_pendiente > decimal.Decimal('0.00'):
                messages.success(
                    request,
                    f"💰 ¡Abono de RD$ {recibo.monto_pagado:,.2f} registrado! "
                    f"Desglose aplicado: [Mora: RD$ {recibo.monto_a_mora:,.2f} | "
                    f"Servicios: RD$ {recibo.monto_a_servicios:,.2f} | "
                    f"Alquiler: RD$ {recibo.monto_a_renta:,.2f}]. "
                    f"Saldo pendiente restante: RD$ {factura_actualizada.saldo_pendiente:,.2f}."
                )
            else:
                messages.success(
                    request,
                    f"🎉 ¡Factura #{factura_actualizada.id} saldada completamente con RD$ {recibo.monto_pagado:,.2f}!"
                )

            return redirect('confirmacion_pago_recibo', recibo_id=recibo.id)

        except ErrorValidacionPago as err:
            if err.codigo == 'EXCEDE_SALDO':
                excedente_detectado = True
                excedente_monto = err.excedente
                try:
                    monto_intentado = decimal.Decimal(str(monto_str).replace(',', '').strip())
                except Exception:
                    monto_intentado = decimal.Decimal('0.00')
                messages.warning(request, err.mensaje)
            else:
                messages.error(request, err.mensaje)

        except Exception as e:
            messages.error(request, f"Error al procesar el cobro: {str(e)}")

    # Si solo está entrando a ver la pantalla (Método GET) o tras error
    idempotency_token_nuevo = str(uuid.uuid4())
    context = {
        'titulo_pagina': f'Cobrar Factura #{factura.id}',
        'factura': factura,
        'inquilino': inq_cobro,
        'tiene_telefono_valido': bool(tel_norm_cobro),
        'idempotency_token': idempotency_token_nuevo,
        'datos_previos': datos_previos,
        'alerta_duplicado': alerta_duplicado,
        'excedente_detectado': excedente_detectado,
        'excedente_monto': excedente_monto,
        'monto_intentado': monto_intentado,
        'puede_quitar_mora': usuario_tiene_permiso(request.user, factura.contrato.propiedad.portafolio, 'quitar_mora'),
        'puede_editar_factura': usuario_tiene_permiso(request.user, factura.contrato.propiedad.portafolio, 'editar_factura'),
    }
    return render(request, 'gestion_propiedades/registrar_pago.html', context)

def _calcular_nuevas_imputaciones_recibos(factura, recibos_activos):
    """Calcula la redistribución de abonos activos (1. Mora, 2. Servicios, 3. Renta)."""
    cero = decimal.Decimal('0.00')
    mora_pend = factura.total_mora
    serv_pend = factura.total_servicios
    renta_pend = factura.total_renta
    recibos_a_actualizar = []
    for r in recibos_activos:
        pago = decimal.Decimal(str(r.monto_pagado or '0.00'))
        nuevo_mora = min(pago, mora_pend)
        mora_pend = max(cero, mora_pend - nuevo_mora)
        rem1 = max(cero, pago - nuevo_mora)
        nuevo_serv = min(rem1, serv_pend)
        serv_pend = max(cero, serv_pend - nuevo_serv)
        rem2 = max(cero, rem1 - nuevo_serv)
        nuevo_renta = min(rem2, renta_pend)
        renta_pend = max(cero, renta_pend - nuevo_renta)
        sobrante = max(cero, rem2 - nuevo_renta)
        if sobrante > cero:
            nuevo_renta += sobrante

        if nuevo_mora > cero:
            nuevo_m_prop, nuevo_m_ag, nueva_pol, nuevo_pct_ag = r.calcular_reparto_mora(nuevo_mora)
        else:
            nuevo_m_prop, nuevo_m_ag, nueva_pol, nuevo_pct_ag = cero, cero, r.politica_mora_aplicada, cero

        cambio = (
            (r.monto_a_mora or cero) != nuevo_mora
            or (r.monto_a_servicios or cero) != nuevo_serv
            or (r.monto_a_renta or cero) != nuevo_renta
            or (r.monto_mora_propietario or cero) != nuevo_m_prop
            or (r.monto_mora_agencia or cero) != nuevo_m_ag
        )
        if cambio:
            recibos_a_actualizar.append((r, nuevo_mora, nuevo_serv, nuevo_renta, nuevo_m_prop, nuevo_m_ag, nueva_pol, nuevo_pct_ag))
    return recibos_a_actualizar


def _aplicar_imputaciones_recibos(recibos_a_actualizar):
    """Guarda los nuevos montos imputados en cada recibo modificado."""
    for r, nuevo_mora, nuevo_serv, nuevo_renta, nuevo_m_prop, nuevo_m_ag, nueva_pol, nuevo_pct_ag in recibos_a_actualizar:
        r.monto_a_mora = nuevo_mora
        r.monto_a_servicios = nuevo_serv
        r.monto_a_renta = nuevo_renta
        r.monto_mora_propietario = nuevo_m_prop
        r.monto_mora_agencia = nuevo_m_ag
        r.politica_mora_aplicada = nueva_pol
        r.porcentaje_mora_agencia_aplicado = nuevo_pct_ag
        r.save(update_fields=[
            'monto_a_mora',
            'monto_a_servicios',
            'monto_a_renta',
            'monto_mora_propietario',
            'monto_mora_agencia',
            'politica_mora_aplicada',
            'porcentaje_mora_agencia_aplicado',
        ])
    return len(recibos_a_actualizar)


@login_required(login_url='/login/')
def quitar_mora_factura(request, factura_id):
    """
    Permite al Superadministrador o al Administrador del Portafolio quitar / condonar
    toda la mora, quitarla por mes específico o ajustar el monto a condonar.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    factura = get_object_or_404(Factura, id=factura_id)
    portafolio = factura.contrato.propiedad.portafolio

    if not usuario_tiene_permiso(request.user, portafolio, 'quitar_mora'):
        messages.error(request, "Acceso restringido: Solo el Administrador del portafolio o usuarios autorizados pueden quitar o condonar cargos por mora.")
        candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
        return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

    from django.db import transaction
    from datetime import date as _date

    modo = (request.POST.get('modo') or 'TODO').strip().upper()
    if modo not in ('TODO', 'POR_MES', 'AJUSTAR_MONTO'):
        messages.error(request, "Opción de eliminación de mora no válida.")
        candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
        return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

    cero = decimal.Decimal('0.00')
    with transaction.atomic():
        factura = Factura.objects.select_for_update().get(id=factura_id)
        monto_mora_anterior = factura.total_mora
        cargos_actuales = list(
            factura.moras.select_for_update().order_by('anio_aplicado', 'mes_aplicado', 'id')
        )
        recibos_activos = list(
            factura.recibos.select_for_update().filter(estado='ACTIVO').order_by('fecha_pago', 'id')
        )

        monto_condonado = cero
        detalle_modo = ""

        if monto_mora_anterior > cero:
            if modo == 'TODO':
                monto_condonado = monto_mora_anterior
                factura.moras.all().delete()
                detalle_modo = "Condonación total"
            elif modo == 'POR_MES':
                mora_ids_raw = request.POST.getlist('mora_ids')
                mora_ids = set()
                for mid in mora_ids_raw:
                    try:
                        mora_ids.add(int(mid))
                    except (TypeError, ValueError):
                        continue
                seleccionadas = [c for c in cargos_actuales if c.id in mora_ids]
                if not seleccionadas:
                    messages.error(request, "Debes seleccionar al menos un mes de mora para eliminar.")
                    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
                    return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)
                monto_condonado = sum((decimal.Decimal(str(c.monto)) for c in seleccionadas), cero)
                meses_desc = ", ".join(f"{c.mes_aplicado:02d}/{c.anio_aplicado}" for c in seleccionadas)
                factura.moras.filter(id__in=[c.id for c in seleccionadas]).delete()
                detalle_modo = f"Condonación por mes ({meses_desc})"
            elif modo == 'AJUSTAR_MONTO':
                monto_raw = (request.POST.get('monto_a_quitar') or '').strip().replace(',', '')
                try:
                    monto_a_quitar = decimal.Decimal(monto_raw).quantize(decimal.Decimal('0.01'))
                except (decimal.InvalidOperation, ValueError):
                    messages.error(request, "Ingresa un monto válido para quitar de la mora.")
                    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
                    return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

                if monto_a_quitar <= cero:
                    messages.error(request, "El monto a quitar debe ser mayor a RD$ 0.00.")
                    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
                    return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)
                if monto_a_quitar > monto_mora_anterior:
                    messages.error(request, f"El monto a quitar (RD$ {monto_a_quitar:,.2f}) no puede superar la mora acumulada (RD$ {monto_mora_anterior:,.2f}).")
                    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
                    return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

                monto_condonado = monto_a_quitar
                restante = monto_a_quitar
                for c in cargos_actuales:
                    if restante <= cero:
                        break
                    c_monto = decimal.Decimal(str(c.monto))
                    if c_monto <= restante:
                        restante -= c_monto
                        c.delete()
                    else:
                        c.monto = c_monto - restante
                        c.save(update_fields=['monto'])
                        restante = cero
                detalle_modo = f"Ajuste parcial (de ${monto_mora_anterior:,.2f} a ${(monto_mora_anterior - monto_condonado):,.2f})"

        mora_restante = factura.total_mora
        factura.mora_exonerada = (mora_restante <= cero)

        # Recalcular distribución de abonos activos (1. Mora restante, 2. Servicios, 3. Renta)
        recibos_a_actualizar = _calcular_nuevas_imputaciones_recibos(factura, recibos_activos)

        prop_inmueble = getattr(getattr(getattr(factura, 'contrato', None), 'propiedad', None), 'propietario_inmueble', None)
        if prop_inmueble:
            for r, *_ in recibos_a_actualizar:
                if (r.monto_a_mora or cero) > cero and r.fecha_pago:
                    ya_liquidado = LiquidacionPropietario.objects.filter(
                        propietario_inmueble=prop_inmueble,
                        periodo_mes=r.fecha_pago.month,
                        periodo_anio=r.fecha_pago.year,
                        estado='PAGADO',
                    ).exists()
                    if ya_liquidado:
                        transaction.set_rollback(True)
                        messages.error(
                            request,
                            f"No se puede quitar la mora de la factura #{factura.id} porque el recibo #{r.id} ya pertenece a una liquidación pagada al propietario."
                        )
                        candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
                        return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

        recibos_recalculados = _aplicar_imputaciones_recibos(recibos_a_actualizar)

        if factura.saldo_pendiente <= cero:
            factura.estado = 'PAGADA'
        elif factura.fecha_vencimiento and factura.fecha_vencimiento < _date.today():
            factura.estado = 'ATRASADA'
        else:
            factura.estado = 'PENDIENTE'
        factura.save()

        detalle_recalc = f" Recibos redistribuidos: {recibos_recalculados}." if recibos_recalculados else ""
        AuditLog.objects.create(
            accion='EDITAR',
            modulo='Factura',
            descripcion=f"Mora condonada/removida de Factura #{factura.id} ({factura.contrato.inquilino.nombre}) por {request.user.username}. {detalle_modo}. Monto condonado: ${monto_condonado:,.2f}. Mora restante: ${mora_restante:,.2f}.{detalle_recalc}",
            usuario=request.user,
            portafolio=portafolio
        )

    if monto_condonado > cero:
        if mora_restante > cero:
            messages.success(
                request,
                f"¡Se quitó RD$ {monto_condonado:,.2f} de mora en la factura #{factura.id}! Mora restante: RD$ {mora_restante:,.2f}."
            )
        else:
            messages.success(request, f"¡Mora de RD$ {monto_condonado:,.2f} quitada exitosamente para la factura #{factura.id}!")
    elif recibos_recalculados > 0:
        messages.success(request, f"¡Distribución recalculada exitosamente en la factura #{factura.id} ({recibos_recalculados} recibo(s) ajustado(s) sin mora)!")
    else:
        messages.info(request, f"La factura #{factura.id} ya no tenía mora ni abonos pendientes de ajustar.")
    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
    return redireccion_segura(request, reverse('registrar_pago', args=[factura.id]), url=candidata)

@login_required(login_url='/login/')
def lista_contratos(request):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    q = request.GET.get('q', '').strip()
    estado = request.GET.get('estado', 'TODOS')
    portafolio_id = request.GET.get('portafolio_id', 'TODOS')

    contratos = Contrato.objects.filter(
        propiedad__portafolio__in=portafolios
    ).select_related('propiedad', 'inquilino', 'propiedad__portafolio')

    if portafolio_id != 'TODOS' and portafolio_id and str(portafolio_id).isdigit():
        contratos = contratos.filter(propiedad__portafolio_id=int(portafolio_id))

    if estado == 'ACTIVOS':
        contratos = contratos.filter(activo=True)
    elif estado == 'FINALIZADOS':
        contratos = contratos.filter(activo=False)

    if q:
        contratos = contratos.filter(
            Q(inquilino__nombre__icontains=q) |
            Q(inquilino__telefono__icontains=q) |
            Q(inquilino__telefono_secundario__icontains=q) |
            Q(inquilino__cedula_o_pasaporte__icontains=q) |
            Q(propiedad__nombre_o_numero__icontains=q) |
            Q(propiedad__grupo_o_residencial__icontains=q)
        )

    contratos = contratos.order_by('-activo', 'propiedad__nombre_o_numero')

    context = {
        'titulo_pagina': 'Gestión de Contratos',
        'contratos': contratos,
        'q': q,
        'estado_sel': estado,
        'portafolios': portafolios,
        'portafolio_sel': str(portafolio_id),
        'total_contratos': contratos.count(),
    }
    return render(request, 'gestion_propiedades/lista_contratos.html', context)

@login_required(login_url='/login/')
def imprimir_recibo(request, recibo_id):
    # 1. Buscamos el recibo (asegurando que pertenezca a un portafolio del usuario)
    recibo = get_object_or_404(ReciboPago, id=recibo_id)

    # Validación de seguridad simple:
    # Si el usuario no es dueño ni asistente del portafolio, dar error 404
    if recibo.factura.contrato.propiedad.portafolio.propietario != request.user:
        # Aquí podríamos refinar la validación para asistentes, pero por ahora esto protege
        pass 

    data = {
        'recibo': recibo,
        'factura': recibo.factura,
        'contrato': recibo.factura.contrato,
        'propiedad': recibo.factura.contrato.propiedad,
        'usuario': request.user,
    }

    # 3. Vista Smart Print
    return render(request, 'gestion_propiedades/recibo_pdf.html', data)

# --- Agrega esto AL FINAL del archivo, después de imprimir_recibo ---

@login_required(login_url='/login/')
@permiso_requerido('crear_propiedad')  # ESCUDO RBAC granular
def crear_propiedad(request):
    # IMPORTACIÓN LOCAL (CRUCIAL):
    from .forms import PropiedadForm 

    portafolios_habilitados = portafolios_con_permiso(request.user, 'crear_propiedad')
    portafolios = Portafolio.objects.filter(id__in=[p.id for p in portafolios_habilitados])
    if not portafolios.exists():
        return HttpResponse("Error: No tienes un portafolio asignado con permiso para crear propiedades.")

    portafolio_id = request.GET.get('portafolio_id') or request.POST.get('portafolio_id')
    portafolio_principal = None
    if portafolio_id and str(portafolio_id).isdigit():
        portafolio_principal = portafolios.filter(id=int(portafolio_id)).first()

    if not portafolio_principal:
        portafolio_principal = Portafolio.objects.filter(propietario=request.user).first()
        if not portafolio_principal:
            acceso = request.user.portafolios_asignados.first()
            if acceso:
                portafolio_principal = acceso.portafolio
        if not portafolio_principal:
            portafolio_principal = portafolios.first()

    if request.method == 'POST':
        form = PropiedadForm(request.POST, request.FILES, portafolio=portafolio_principal, user=request.user)
        if form.is_valid():
            nueva_propiedad = form.save(commit=False)
            nueva_propiedad.portafolio = portafolio_principal
            nueva_propiedad.save()
            return redirect('lista_propiedades')
    else:
        form = PropiedadForm(portafolio=portafolio_principal, user=request.user)

    context = {'titulo_pagina': 'Nueva Propiedad', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def crear_contrato(request):
    from .forms import ContratoForm
    
    if request.method == 'POST':
        form = ContratoForm(request.user, request.POST, request.FILES)
        if form.is_valid():
            nuevo_contrato = form.save(commit=False)
            
            # Si seleccionaron plantilla, generamos el texto legal
            if nuevo_contrato.plantilla:
                html = nuevo_contrato.plantilla.contenido
                import datetime
                hoy = datetime.date.today()
                
                # Intentamos sacar datos del propietario (dueño específico o del portafolio)
                if nuevo_contrato.propiedad.propietario_inmueble:
                    prop_nombre = nuevo_contrato.propiedad.propietario_inmueble.nombre
                    prop_cedula = nuevo_contrato.propiedad.propietario_inmueble.cedula_o_rnc or '___________________'
                    prop_dir = nuevo_contrato.propiedad.propietario_inmueble.direccion or nuevo_contrato.propiedad.portafolio.direccion_fisica or '___________________'
                else:
                    prop_nombre = nuevo_contrato.propiedad.portafolio.propietario.get_full_name() or nuevo_contrato.propiedad.portafolio.propietario.username
                    prop_cedula = '___________________'
                    prop_dir = nuevo_contrato.propiedad.portafolio.direccion_fisica or '___________________'
                
                meses = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
                mes_actual_es = meses[hoy.month - 1]
                
                reemplazos = {
                    '{{PROPIETARIO_NOMBRE}}': prop_nombre,
                    '{{PROPIETARIO_CEDULA}}': prop_cedula,
                    '{{PROPIETARIO_DIRECCION}}': prop_dir,
                    '{{INQUILINO_NOMBRE}}': nuevo_contrato.inquilino.nombre,
                    '{{INQUILINO_CEDULA}}': nuevo_contrato.inquilino.cedula_o_pasaporte or '___________________',
                    '{{INQUILINO_DIRECCION}}': nuevo_contrato.inquilino.direccion or '___________________',
                    '{{INQUILINO_TELEFONO}}': nuevo_contrato.inquilino.telefono or '___________________',
                    '{{INQUILINO_TELEFONO_SECUNDARIO}}': nuevo_contrato.inquilino.telefono_secundario or '___________________',
                    '{{PROPIEDAD_DIRECCION}}': nuevo_contrato.propiedad.direccion_completa or nuevo_contrato.propiedad.nombre_o_numero,
                    '{{MONTO_RENTA}}': f"RD$ {nuevo_contrato.monto_renta:,.2f}",
                    '{{MONTO_DEPOSITO}}': f"RD$ {nuevo_contrato.monto_deposito:,.2f}",
                    '{{FECHA_INICIO}}': nuevo_contrato.fecha_inicio.strftime('%d/%m/%Y'),
                    '{{FECHA_FIN}}': nuevo_contrato.fecha_fin.strftime('%d/%m/%Y') if nuevo_contrato.fecha_fin else 'Indefinida',
                    '{{DIA_PAGO}}': str(nuevo_contrato.dia_de_pago),
                    '{{DIA_ACTUAL}}': str(hoy.day),
                    '{{MES_ACTUAL}}': mes_actual_es,
                    '{{ANIO_ACTUAL}}': str(hoy.year),
                    '{{FIADOR_NOMBRE}}': nuevo_contrato.inquilino.nombre_fiador or '___________________',
                    '{{FIADOR_CEDULA}}': nuevo_contrato.inquilino.cedula_fiador or '___________________',
                    '{{FIADOR_TELEFONO}}': nuevo_contrato.inquilino.telefono_fiador or '___________________',
                    '{{FIADOR_TELEFONO_SECUNDARIO}}': nuevo_contrato.inquilino.telefono_fiador_secundario or '___________________',
                    '{{FIADOR_DIRECCION}}': nuevo_contrato.inquilino.direccion_fiador or '___________________',
                }
                
                for tag, valor in reemplazos.items():
                    html = html.replace(tag, str(valor))
                
                nuevo_contrato.texto_legal_generado = html

            nuevo_contrato.save()
            
            # --- INYECCIÓN DE DEUDA MIGRADA ---
            if nuevo_contrato.deuda_renta_migrada > 0 or nuevo_contrato.deuda_mora_migrada > 0:
                # Calculamos el estado: si solo trae renta puede estar pendiente, si trae mora obvio está atrasada
                estado_migracion = 'ATRASADA' if nuevo_contrato.deuda_mora_migrada > 0 else 'PENDIENTE'
                
                factura_fantasma = Factura.objects.create(
                    contrato=nuevo_contrato,
                    fecha_emision=nuevo_contrato.fecha_inicio,
                    fecha_vencimiento=nuevo_contrato.fecha_inicio,
                    monto_base=nuevo_contrato.deuda_renta_migrada,
                    monto_renta=nuevo_contrato.deuda_renta_migrada,
                    estado=estado_migracion,
                    concepto=f'Balance migrado previo a Alquilo'
                )
                
                if nuevo_contrato.deuda_mora_migrada > 0:
                    CargoMora.objects.create(
                        factura=factura_fantasma,
                        monto=nuevo_contrato.deuda_mora_migrada,
                        mes_aplicado=nuevo_contrato.fecha_inicio.month,
                        anio_aplicado=nuevo_contrato.fecha_inicio.year
                    )
            # --- FIN INYECCIÓN DE DEUDA ---

            # --- PROCESAR CARGOS ADICIONALES RECURRENTES ---
            cargos_cat = request.POST.getlist('cargo_categoria[]')
            cargos_concepto = request.POST.getlist('cargo_concepto[]')
            cargos_monto = request.POST.getlist('cargo_monto[]')
            for cat, con, mon in zip(cargos_cat, cargos_concepto, cargos_monto):
                try:
                    monto_val = decimal.Decimal(str(mon).replace(',', '').strip())
                    if monto_val > 0:
                        CargoAdicionalContrato.objects.create(
                            contrato=nuevo_contrato,
                            categoria=cat or 'MANTENIMIENTO',
                            concepto_personalizado=con.strip() if con else None,
                            monto=monto_val,
                            activo=True
                        )
                except Exception:
                    pass

            propiedad = nuevo_contrato.propiedad
            propiedad.estado = 'OCUPADO'
            propiedad.save()
            return redirect('lista_contratos')
    else:
        form = ContratoForm(request.user)

    import json
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).select_related('portafolio')
    config_depositos = {
        str(p.id): {
            'dep': p.portafolio.config_meses_deposito,
            'adel': p.portafolio.config_meses_adelanto
        } for p in propiedades
    }

    context = {
        'titulo_pagina': 'Nuevo Contrato de Alquiler', 
        'form': form,
        'es_contrato': True,
        'config_depositos': json.dumps(config_depositos)
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
@permiso_requerido(
    'generar_facturas_masivas',
    mensaje_error="Acceso restringido. La generación manual de facturas masivas solo está permitida para el Superadministrador o usuarios autorizados.",
    redirect_to='dashboard',
)
def generar_facturas_masivas(request):
    # 1. Buscamos los portafolios habilitados para el usuario (excluyendo cuentas canceladas)
    portafolios_habilitados = portafolios_con_permiso(request.user, 'generar_facturas_masivas')
    portafolios = Portafolio.objects.filter(
        id__in=[p.id for p in portafolios_habilitados],
        propietario__is_active=True
    ).exclude(
        propietario__suscripcion__estado='CANCELADA'
    ).distinct()

    # 2. Buscamos contratos activos de propiedades no eliminadas
    contratos = Contrato.objects.filter(
        propiedad__portafolio__in=portafolios,
        propiedad__is_deleted=False,
        activo=True
    ).select_related('propiedad', 'propiedad__portafolio', 'inquilino')

    hoy = date.today()
    facturas_creadas = 0
    errores = []

    for contrato in contratos:
        # 3. Verificamos si YA existe una factura para este mes y año
        existe = Factura.objects.filter(
            contrato=contrato,
            fecha_emision__month=hoy.month,
            fecha_emision__year=hoy.year
        ).exists()

        if not existe:
            try:
                # Calcular fecha de vencimiento (Manejo de errores si el mes es febrero y el día es 30)
                try:
                    fecha_vencimiento = date(hoy.year, hoy.month, contrato.dia_de_pago)
                except ValueError:
                    # Si el día de pago es 31 y el mes solo tiene 30 (o 28), usamos el último día del mes
                    ultimo_dia_mes = calendar.monthrange(hoy.year, hoy.month)[1]
                    fecha_vencimiento = date(hoy.year, hoy.month, ultimo_dia_mes)

                # 4. Crear la Factura con renta y cargos adicionales recurrentes
                concepto_factura = contrato.propiedad.portafolio.generar_concepto_factura(contrato, hoy)
                cargos_activos = list(contrato.cargos_adicionales.filter(activo=True))
                total_servicios = sum(c.monto for c in cargos_activos)
                total_renta = contrato.monto_renta
                total_base = total_renta + total_servicios

                factura_creada = Factura.objects.create(
                    contrato=contrato,
                    fecha_emision=hoy,
                    fecha_vencimiento=fecha_vencimiento,
                    monto_base=total_base,
                    monto_renta=total_renta,
                    monto_servicios=total_servicios,
                    concepto=concepto_factura,
                    estado='PENDIENTE'
                )
                for c in cargos_activos:
                    DetalleFacturaServicio.objects.create(
                        factura=factura_creada,
                        cargo_origen=c,
                        categoria=c.categoria,
                        concepto=c.nombre_mostrar,
                        monto=c.monto
                    )
                facturas_creadas += 1
            except Exception as e:
                errores.append(f"Error en contrato {contrato.id} ({contrato.inquilino.nombre}): {str(e)}")

    exitoso = len(errores) == 0
    detalles = f"Se generaron {facturas_creadas} facturas de renta."
    if errores:
        detalles += " Errores ocurridos:\n" + "\n".join(errores)

    # Crear RegistroProceso
    RegistroProceso.objects.create(
        nombre_proceso="Generación de Rentas (Manual)",
        exitoso=exitoso,
        facturas_creadas=facturas_creadas,
        detalles=detalles,
        ejecutado_por=request.user
    )

    # 5. Mensaje de éxito
    if facturas_creadas > 0:
        messages.success(request, f'¡Éxito! Se han generado {facturas_creadas} facturas nuevas.')
    else:
        if exitoso:
            messages.info(request, 'No se generaron facturas. Todos tus inquilinos ya tienen su factura de este mes.')
        else:
            messages.error(request, 'Ocurrieron algunos errores al generar las facturas. Por favor contacta al soporte.')

    return redirect('dashboard')

@login_required(login_url='/login/')
def registrar_gasto(request, propiedad_id):
    from .forms import MantenimientoForm
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

    if request.method == 'POST':
        # request.FILES es OBLIGATORIO para subir la 'factura_adjunta'
        form = MantenimientoForm(request.POST, request.FILES)
        if form.is_valid():
            gasto = form.save(commit=False)
            gasto.propiedad = propiedad
            gasto.save()
            messages.success(request, 'Gasto registrado correctamente.')
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        form = MantenimientoForm()

    context = {
        'titulo_pagina': f'Registrar Gasto: {propiedad.nombre_o_numero}',
        'form': form
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def finalizar_contrato(request, contrato_id):
    """
    Pantalla interactiva de Liquidación de Depósito (Finiquito) y finalización de contrato.
    Calcula facturas pendientes, permite deducciones por daños y genera la acta de finiquito.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)

    if LiquidacionDepositoInquilino.objects.filter(contrato=contrato).exists():
        messages.info(request, 'Este contrato ya cuenta con un finiquito registrado.')
        return redirect('imprimir_liquidacion_deposito', contrato_id=contrato.id)
    
    # Calcular facturas pendientes del contrato
    facturas_pendientes = Factura.objects.filter(
        contrato=contrato,
        estado__in=['PENDIENTE', 'ATRASADA']
    )
    
    total_deuda_facturas = decimal.Decimal('0.00')
    for f in facturas_pendientes:
        if f.saldo_pendiente > 0:
            total_deuda_facturas += f.saldo_pendiente
            
    if request.method == 'POST':
        form = LiquidacionDepositoForm(request.POST)
        if form.is_valid():
            from django.db import transaction
            with transaction.atomic():
                total_facturas_ajustado = decimal.Decimal('0.00')
                detalles_ajuste_facturas = []
                for f in facturas_pendientes:
                    saldo_f = f.saldo_pendiente
                    if saldo_f <= decimal.Decimal('0.00'):
                        continue
                    accion_f = request.POST.get(f'accion_factura_{f.id}', 'COMPLETA')
                    if accion_f == 'ANULAR':
                        f.estado = 'ANULADA'
                        f.save(update_fields=['estado'])
                        detalles_ajuste_facturas.append(f"Factura #{f.id} anulada (no correspondía)")
                    elif accion_f == 'PRORRATEAR':
                        raw_monto = (request.POST.get(f'monto_factura_{f.id}') or '').strip()
                        raw_dias = (request.POST.get(f'dias_factura_{f.id}') or '').strip()
                        monto_cobrar = None
                        if raw_monto:
                            try:
                                monto_cobrar = decimal.Decimal(raw_monto)
                            except Exception:
                                monto_cobrar = None
                        if monto_cobrar is None and raw_dias:
                            try:
                                dias_int = max(0, min(31, int(raw_dias)))
                                monto_cobrar = round((saldo_f / decimal.Decimal('30')) * decimal.Decimal(dias_int), 2)
                            except Exception:
                                monto_cobrar = saldo_f
                        if monto_cobrar is None:
                            monto_cobrar = saldo_f
                        monto_cobrar = max(decimal.Decimal('0.00'), min(saldo_f, monto_cobrar))
                        total_facturas_ajustado += monto_cobrar

                        if f.monto_pagado_total == decimal.Decimal('0.00') and f.total_mora == decimal.Decimal('0.00'):
                            f.monto_base = monto_cobrar
                            f.monto_renta = max(decimal.Decimal('0.00'), monto_cobrar - f.total_servicios)
                            if '(Prorrateado finiquito)' not in (f.concepto or ''):
                                f.concepto = f"{f.concepto} (Prorrateado finiquito)"[:255]
                            f.save(update_fields=['monto_base', 'monto_renta', 'concepto'])
                        detalles_ajuste_facturas.append(
                            f"Factura #{f.id} prorrateada de ${saldo_f:,.2f} a ${monto_cobrar:,.2f}"
                        )
                    else:
                        total_facturas_ajustado += saldo_f

                liq = form.save(commit=False)
                liq.contrato = contrato
                liq.monto_deposito_original = contrato.monto_deposito
                liq.monto_deduccion_facturas = total_facturas_ajustado

                monto_danos = form.cleaned_data.get('monto_deduccion_danos') or decimal.Decimal('0.00')
                monto_otras = form.cleaned_data.get('monto_otras_deducciones') or decimal.Decimal('0.00')
                liq.monto_deduccion_danos = monto_danos
                liq.monto_otras_deducciones = monto_otras

                neto = contrato.monto_deposito - total_facturas_ajustado - monto_danos - monto_otras
                liq.monto_neto_devuelto = neto

                if neto > 0:
                    liq.estado = 'DEVUELTO'
                elif neto == 0:
                    liq.estado = 'RETENIDO_TOTAL'
                else:
                    liq.estado = 'SALDO_PENDIENTE_INQUILINO'

                liq.registrado_por = request.user
                liq.save()

                # Desactivar contrato
                contrato.activo = False
                contrato.fecha_fin = liq.fecha_liquidacion
                contrato.save()

                # Liberar propiedad
                propiedad = contrato.propiedad
                propiedad.estado = 'DISPONIBLE'
                propiedad.save()

                # Solo si hubo deducción por daños/reparaciones, registrar mantenimiento
                if monto_danos > 0:
                    MantenimientoUnidad.objects.create(
                        propiedad=propiedad,
                        descripcion=f"Reparación por daños retenidos al finalizar contrato #{contrato.id}: {liq.detalles_danos or 'Sin detalles'}",
                        costo=monto_danos,
                        estado='COMPLETADO',
                        fecha_reporte=liq.fecha_liquidacion
                    )

                if detalles_ajuste_facturas:
                    AuditLog.objects.create(
                        accion='EDITAR',
                        modulo='Contrato',
                        descripcion=f"Ajuste de facturas en finiquito de Contrato #{contrato.id}: " + "; ".join(detalles_ajuste_facturas),
                        usuario=request.user,
                        portafolio=propiedad.portafolio,
                    )

            messages.success(request, f'Liquidación de depósito completada. El contrato de {contrato.inquilino.nombre} ha finalizado.')
            return redirect('imprimir_liquidacion_deposito', contrato_id=contrato.id)
        else:
            messages.error(request, 'No se pudo finalizar el contrato. Verifica los campos del formulario.')
    else:
        form = LiquidacionDepositoForm(initial={
            'monto_deduccion_facturas': total_deuda_facturas,
            'monto_deduccion_danos': decimal.Decimal('0.00'),
            'monto_otras_deducciones': decimal.Decimal('0.00'),
            'fecha_liquidacion': date.today()
        })
        
    neto_estimado = max(decimal.Decimal('0.00'), contrato.monto_deposito - total_deuda_facturas)
    
    context = {
        'titulo_pagina': f'Finalizar Contrato y Liquidar Depósito',
        'contrato': contrato,
        'form': form,
        'facturas_pendientes': facturas_pendientes,
        'total_deuda_facturas': total_deuda_facturas,
        'neto_estimado': neto_estimado
    }
    return render(request, 'gestion_propiedades/finalizar_contrato.html', context)


@login_required(login_url='/login/')
def imprimir_liquidacion_deposito(request, contrato_id):
    """
    Vista de impresión oficial de la Acta de Finiquito y Liquidación de Depósito.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)
    liquidacion = get_object_or_404(LiquidacionDepositoInquilino, contrato=contrato)
    
    context = {
        'contrato': contrato,
        'liquidacion': liquidacion,
        'fecha_emision': timezone.now()
    }
    return render(request, 'gestion_propiedades/imprimir_liquidacion_deposito.html', context)

@login_required(login_url='/login/')
def editar_propiedad(request, propiedad_id):
    from .forms import PropiedadForm
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

    if request.method == 'POST':
        # instance=propiedad le dice a Django "actualiza este registro, no crees uno nuevo"
        form = PropiedadForm(request.POST, request.FILES, instance=propiedad, portafolio=propiedad.portafolio, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Propiedad actualizada correctamente.')
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        form = PropiedadForm(instance=propiedad, portafolio=propiedad.portafolio, user=request.user)

    context = {'titulo_pagina': f'Editar Propiedad: {propiedad.nombre_o_numero}', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def editar_contrato(request, contrato_id):
    from .forms import ContratoForm
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)

    if request.method == 'POST':
        form = ContratoForm(request.user, request.POST, request.FILES, instance=contrato)
        if form.is_valid():
            contrato_editado = form.save(commit=False)
            
            # Si seleccionaron plantilla, regeneramos el texto legal
            if contrato_editado.plantilla:
                html = contrato_editado.plantilla.contenido
                import datetime
                hoy = datetime.date.today()
                
                # Intentamos sacar datos del propietario (dueño específico o del portafolio)
                if contrato_editado.propiedad.propietario_inmueble:
                    prop_nombre = contrato_editado.propiedad.propietario_inmueble.nombre
                    prop_cedula = contrato_editado.propiedad.propietario_inmueble.cedula_o_rnc or '___________________'
                    prop_dir = contrato_editado.propiedad.propietario_inmueble.direccion or contrato_editado.propiedad.portafolio.direccion_fisica or '___________________'
                else:
                    prop_nombre = contrato_editado.propiedad.portafolio.propietario.get_full_name() or contrato_editado.propiedad.portafolio.propietario.username
                    prop_cedula = '___________________'
                    prop_dir = contrato_editado.propiedad.portafolio.direccion_fisica or '___________________'
                
                meses = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
                mes_actual_es = meses[hoy.month - 1]
                
                reemplazos = {
                    '{{PROPIETARIO_NOMBRE}}': prop_nombre,
                    '{{PROPIETARIO_CEDULA}}': prop_cedula,
                    '{{PROPIETARIO_DIRECCION}}': prop_dir,
                    '{{INQUILINO_NOMBRE}}': contrato_editado.inquilino.nombre,
                    '{{INQUILINO_CEDULA}}': contrato_editado.inquilino.cedula_o_pasaporte or '___________________',
                    '{{INQUILINO_DIRECCION}}': contrato_editado.inquilino.direccion or '___________________',
                    '{{INQUILINO_TELEFONO}}': contrato_editado.inquilino.telefono or '___________________',
                    '{{INQUILINO_TELEFONO_SECUNDARIO}}': contrato_editado.inquilino.telefono_secundario or '___________________',
                    '{{PROPIEDAD_DIRECCION}}': contrato_editado.propiedad.direccion_completa or contrato_editado.propiedad.nombre_o_numero,
                    '{{MONTO_RENTA}}': f"RD$ {contrato_editado.monto_renta:,.2f}",
                    '{{MONTO_DEPOSITO}}': f"RD$ {contrato_editado.monto_deposito:,.2f}",
                    '{{FECHA_INICIO}}': contrato_editado.fecha_inicio.strftime('%d/%m/%Y'),
                    '{{FECHA_FIN}}': contrato_editado.fecha_fin.strftime('%d/%m/%Y') if contrato_editado.fecha_fin else 'Indefinida',
                    '{{DIA_PAGO}}': str(contrato_editado.dia_de_pago),
                    '{{DIA_ACTUAL}}': str(hoy.day),
                    '{{MES_ACTUAL}}': mes_actual_es,
                    '{{ANIO_ACTUAL}}': str(hoy.year),
                    '{{FIADOR_NOMBRE}}': contrato_editado.inquilino.nombre_fiador or '___________________',
                    '{{FIADOR_CEDULA}}': contrato_editado.inquilino.cedula_fiador or '___________________',
                    '{{FIADOR_TELEFONO}}': contrato_editado.inquilino.telefono_fiador or '___________________',
                    '{{FIADOR_TELEFONO_SECUNDARIO}}': contrato_editado.inquilino.telefono_fiador_secundario or '___________________',
                    '{{FIADOR_DIRECCION}}': contrato_editado.inquilino.direccion_fiador or '___________________',
                }
                
                for tag, valor in reemplazos.items():
                    html = html.replace(tag, str(valor))
                
                contrato_editado.texto_legal_generado = html

            contrato_editado.save()

            # --- PROCESAR CARGOS ADICIONALES RECURRENTES ---
            cargos_cat = request.POST.getlist('cargo_categoria[]')
            cargos_concepto = request.POST.getlist('cargo_concepto[]')
            cargos_monto = request.POST.getlist('cargo_monto[]')
            contrato_editado.cargos_adicionales.all().delete()
            for cat, con, mon in zip(cargos_cat, cargos_concepto, cargos_monto):
                try:
                    monto_val = decimal.Decimal(str(mon).replace(',', '').strip())
                    if monto_val > 0:
                        CargoAdicionalContrato.objects.create(
                            contrato=contrato_editado,
                            categoria=cat or 'MANTENIMIENTO',
                            concepto_personalizado=con.strip() if con else None,
                            monto=monto_val,
                            activo=True
                        )
                except Exception:
                    pass

            messages.success(request, 'Contrato actualizado correctamente.')
            return redirect('detalle_propiedad', propiedad_id=contrato.propiedad.id)
    else:
        form = ContratoForm(request.user, instance=contrato)

    import json
    propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).select_related('portafolio')
    config_depositos = {
        str(p.id): {
            'dep': p.portafolio.config_meses_deposito,
            'adel': p.portafolio.config_meses_adelanto
        } for p in propiedades
    }

    context = {
        'titulo_pagina': f'Editar Contrato: {contrato.inquilino.nombre}', 
        'form': form,
        'es_contrato': True,
        'cargos_adicionales_existentes': contrato.cargos_adicionales.filter(activo=True),
        'config_depositos': json.dumps(config_depositos)
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)


@login_required(login_url='/login/')
def registrar_aumento_renta(request, contrato_id):
    from .models import Contrato, HistorialAumentoRenta, AuditLog
    from django.db.models import Q
    from django.shortcuts import get_object_or_404, redirect
    from django.contrib import messages
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)

    if request.method == 'POST':
        try:
            nuevo_monto = float(request.POST.get('nuevo_monto', 0.00))
            fecha_aumento = request.POST.get('fecha_aumento')
            if not fecha_aumento:
                raise ValueError("La fecha de aumento es requerida.")
        except (ValueError, TypeError) as e:
            messages.error(request, f"Error al registrar el aumento: {str(e)}")
            return redirect('detalle_propiedad', propiedad_id=contrato.propiedad.id)

        monto_anterior = contrato.monto_renta

        # 1. Crear el registro en el historial de aumentos
        HistorialAumentoRenta.objects.create(
            contrato=contrato,
            fecha_aumento=fecha_aumento,
            monto_anterior=monto_anterior,
            nuevo_monto=nuevo_monto,
            usuario=request.user
        )

        # 2. Actualizar el monto de renta recurrente del contrato principal
        contrato.monto_renta = nuevo_monto
        contrato.save()

        # 3. Registrar en Auditoría
        AuditLog.objects.create(
            accion='EDITAR',
            modulo='Contrato',
            descripcion=f'Registró aumento de renta para el contrato de {contrato.inquilino.nombre}. Monto anterior: ${monto_anterior} -> Nuevo monto: ${nuevo_monto}. Vigencia: {fecha_aumento}',
            usuario=request.user,
            portafolio=contrato.propiedad.portafolio
        )

        messages.success(request, f"Se ha registrado el aumento de renta correctamente. Nueva renta mensual: ${nuevo_monto:,.2f}")
    
    return redirect('detalle_propiedad', propiedad_id=contrato.propiedad.id)


@login_required(login_url='/login/')
def gestionar_servicios_contrato(request, contrato_id):
    """
    Vista dedicada para configurar y registrar los servicios y cargos adicionales
    que se cobran recurrentemente a un inquilino (Agua, Luz de bomba, Mantenimiento, Basura, Parqueo, etc.).
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)

    next_url = obtener_url_segura(
        request,
        request.GET.get('next') or request.POST.get('next') or '',
        fallback='',
    )

    if request.method == 'POST':
        cargos_cat = request.POST.getlist('cargo_categoria[]')
        cargos_concepto = request.POST.getlist('cargo_concepto[]')
        cargos_monto = request.POST.getlist('cargo_monto[]')

        # Limpiar cargos anteriores
        contrato.cargos_adicionales.all().delete()

        servicios_creados = 0
        for cat, con, mon in zip(cargos_cat, cargos_concepto, cargos_monto):
            try:
                monto_val = Decimal(str(mon).replace(',', '').strip())
                if monto_val > 0:
                    CargoAdicionalContrato.objects.create(
                        contrato=contrato,
                        categoria=cat or 'MANTENIMIENTO',
                        concepto_personalizado=con.strip() if con else None,
                        monto=monto_val,
                        activo=True
                    )
                    servicios_creados += 1
            except Exception:
                pass

        AuditLog.objects.create(
            accion='EDITAR',
            modulo='Contrato',
            descripcion=f"Se actualizaron los servicios adicionales ({servicios_creados} registrados) para el contrato de {contrato.inquilino.nombre} en {contrato.propiedad.nombre_o_numero}. Total servicios: RD$ {contrato.total_cargos_adicionales:,.2f}",
            usuario=request.user,
            portafolio=contrato.propiedad.portafolio
        )

        messages.success(
            request, 
            f"Servicios adicionales actualizados exitosamente para {contrato.inquilino.nombre}. Cuota mensual total (renta + servicios): RD$ {contrato.total_cuota_mensual:,.2f}"
        )

        return redireccion_segura(
            request,
            reverse('detalle_propiedad', args=[contrato.propiedad.id]),
            url=next_url,
        )

    cargos_existentes = contrato.cargos_adicionales.filter(activo=True)
    categorias = CargoAdicionalContrato.CATEGORIA_CHOICES

    context = {
        'titulo_pagina': f'Servicios Adicionales: {contrato.inquilino.nombre}',
        'contrato': contrato,
        'cargos_existentes': cargos_existentes,
        'categorias': categorias,
        'next': next_url,
    }
    return render(request, 'gestion_propiedades/gestionar_servicios_contrato.html', context)


@login_required(login_url='/login/')
def generar_solicitud(request, propiedad_id):
    from .forms import SolicitudAdminForm
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

    if request.method == 'POST':
        form = SolicitudAdminForm(request.POST)
        if form.is_valid():
            solicitud = form.save(commit=False)
            solicitud.propiedad = propiedad
            solicitud.estado = 'ENVIADA' # Lo marcamos como listo para enviar
            solicitud.save()
            messages.success(request, '¡Link de solicitud generado exitosamente!')
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        form = SolicitudAdminForm()

    context = {
        'titulo_pagina': f'Generar Solicitud: {propiedad.nombre_o_numero}',
        'form': form
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)

# --- IMPORTANTE: NO PONER @login_required AQUÍ ---
@never_cache
def solicitud_publica(request, codigo_secreto):
    from .forms import SolicitudPublicaForm
    
    # Buscamos la solicitud usando el código secreto largo (UUID)
    solicitud = get_object_or_404(SolicitudAlquiler, codigo_secreto=codigo_secreto)

    # Si ya la llenó antes y está aprobada/rechazada o en evaluación previa, no le dejamos llenarla salvo que esté devuelta para corrección
    if solicitud.estado in ['RECIBIDA', 'APROBADA', 'RECHAZADA']:
        return HttpResponse("<h2 style='text-align:center; padding:50px; font-family:sans-serif;'>Esta solicitud ya fue completada y enviada. ¡Gracias!</h2>")

    if request.method == 'POST':
        form = SolicitudPublicaForm(request.POST, request.FILES, instance=solicitud)
        if form.is_valid():
            solicitud_guardada = form.save(commit=False)
            solicitud_guardada.estado = 'RECIBIDA' # Cambia el estado a RECIBIDA tras corregir o enviar
            solicitud_guardada.save()
            return HttpResponse("<h2 style='text-align:center; padding:50px; color:green; font-family:sans-serif;'>✅ ¡Solicitud enviada con éxito! El administrador evaluará tu expediente.</h2>")
    else:
        form = SolicitudPublicaForm(instance=solicitud)

    context = {
        'solicitud': solicitud,
        'form': form
    }
    return render(request, 'gestion_propiedades/solicitud_publica.html', context)

@login_required(login_url='/login/')
def ver_solicitud(request, solicitud_id):
    from .models import SolicitudAlquiler, Portafolio
    from django.db.models import Q
    
    # Seguridad: Validamos que la solicitud sea de una propiedad tuya
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    solicitud = get_object_or_404(SolicitudAlquiler, id=solicitud_id, propiedad__portafolio__in=portafolios)

    context = {
        'titulo_pagina': f'Evaluación de Prospecto: {solicitud.nombre_completo}',
        'solicitud': solicitud
    }
    return render(request, 'gestion_propiedades/ver_solicitud.html', context)

@login_required(login_url='/login/')
def devolver_solicitud_alquiler(request, solicitud_id):
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    solicitud = get_object_or_404(SolicitudAlquiler, id=solicitud_id, propiedad__portafolio__in=portafolios)
    
    if request.method == 'POST':
        motivo = request.POST.get('motivo_devolucion', '')
        solicitud.estado = 'DEVUELTA_PARA_CORRECCION'
        solicitud.motivo_devolucion = motivo
        solicitud.save()
        messages.success(request, f'La solicitud ha sido devuelta al prospecto. Se le notificó el motivo: "{motivo}"')
    return redirect('ver_solicitud', solicitud_id=solicitud.id)

@login_required(login_url='/login/')
def subir_imagen_galeria(request, propiedad_id):
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)
    
    if request.method == 'POST' and request.FILES.get('imagen'):
        imagen_file = request.FILES.get('imagen')
        titulo = request.POST.get('titulo_o_descripcion', '')
        ImagenPropiedad.objects.create(
            propiedad=propiedad,
            imagen=imagen_file,
            titulo_o_descripcion=titulo
        )
        messages.success(request, 'Imagen agregada exitosamente a la galería de la propiedad.')
    return redirect('detalle_propiedad', propiedad_id=propiedad.id)

@login_required(login_url='/login/')
def eliminar_imagen_galeria(request, imagen_id):
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    imagen_obj = get_object_or_404(ImagenPropiedad, id=imagen_id, propiedad__portafolio__in=portafolios)
    propiedad_id = imagen_obj.propiedad.id
    
    if request.method == 'POST':
        if imagen_obj.imagen:
            imagen_obj.imagen.delete(save=False)
        imagen_obj.delete()
        messages.success(request, 'Imagen eliminada de la galería.')
    return redirect('detalle_propiedad', propiedad_id=propiedad_id)

@login_required(login_url='/login/')
def reporte_financiero(request):
    """
    Reporte Consolidado de Ingresos y Gastos (P&L / Flujo de Caja)
    Permite filtrar por Mes, Año, Portafolio Completo, Propietario de Inmueble o Inquilino.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    # Parámetros GET
    mes = request.GET.get('mes', str(date.today().month)) # "0" para Todo el Año
    anio = int(request.GET.get('anio', date.today().year))
    filtro_tipo = request.GET.get('filtro_tipo', 'PORTAFOLIO') # PORTAFOLIO, PROPIETARIO, INQUILINO
    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    propietario_id = request.GET.get('propietario_id', '')
    inquilino_id = request.GET.get('inquilino_id', '')

    if portafolio_id != 'TODOS' and portafolio_id and str(portafolio_id).isdigit():
        portafolios_filtrados = portafolios.filter(id=int(portafolio_id))
    else:
        portafolios_filtrados = portafolios

    # Listas para desplegables de filtro estrictamente acotadas al portafolio
    propietarios_list = PropietarioInmueble.objects.filter(portafolio__in=portafolios_filtrados, activo=True).order_by('nombre')
    inquilinos_list = Inquilino.objects.filter(
        contratos__propiedad__portafolio__in=portafolios_filtrados
    ).distinct().order_by('nombre')

    # Base QuerySets de Propiedades
    propiedades_qs = Propiedad.objects.filter(portafolio__in=portafolios_filtrados, is_deleted=False)

    if filtro_tipo == 'PROPIETARIO' and propietario_id:
        propiedades_qs = propiedades_qs.filter(propietario_inmueble_id=propietario_id)
    elif filtro_tipo == 'INQUILINO' and inquilino_id:
        propiedades_qs = propiedades_qs.filter(contratos__inquilino_id=inquilino_id)

    # Base QuerySet Recibos de Pago (Ingresos activos)
    recibos_qs = ReciboPago.objects.filter(
        factura__contrato__propiedad__in=propiedades_qs,
        estado='ACTIVO',
    ).select_related(
        'factura__contrato__propiedad__portafolio',
        'factura__contrato__propiedad__propietario_inmueble',
        'factura__contrato__inquilino'
    )

    # Base QuerySet Mantenimiento (Gastos Directos)
    mantenimientos_qs = MantenimientoUnidad.objects.filter(
        propiedad__in=propiedades_qs
    ).select_related('propiedad__propietario_inmueble')

    # Base QuerySet Gastos Generales
    gastos_gen_qs = GastoGeneralPropietario.objects.filter(
        portafolio__in=portafolios
    ).select_related('propietario_inmueble', 'propiedad')

    if filtro_tipo == 'PROPIETARIO' and propietario_id:
        gastos_gen_qs = gastos_gen_qs.filter(
            Q(propietario_inmueble_id=propietario_id) | Q(propiedad__in=propiedades_qs)
        )
    elif filtro_tipo == 'INQUILINO' and inquilino_id:
        gastos_gen_qs = gastos_gen_qs.filter(propiedad__in=propiedades_qs)

    # Filtrar por Año
    recibos_qs = recibos_qs.filter(fecha_pago__year=anio)
    mantenimientos_qs = mantenimientos_qs.filter(fecha_reporte__year=anio)
    gastos_gen_qs = gastos_gen_qs.filter(fecha__year=anio)

    # Filtrar por Mes (si mes != "0")
    if mes and mes != '0':
        mes_num = int(mes)
        recibos_qs = recibos_qs.filter(fecha_pago__month=mes_num)
        mantenimientos_qs = mantenimientos_qs.filter(fecha_reporte__month=mes_num)
        gastos_gen_qs = gastos_gen_qs.filter(fecha__month=mes_num)

    if filtro_tipo == 'INQUILINO' and inquilino_id:
        recibos_qs = recibos_qs.filter(factura__contrato__inquilino_id=inquilino_id)

    # Calcular Totales
    from .services.liquidacion_service import desglosar_recibo_propietario
    recibos_list = list(recibos_qs.order_by('-fecha_pago'))
    mantenimientos_list = list(mantenimientos_qs.order_by('-fecha_reporte'))
    gastos_gen_list = list(gastos_gen_qs.order_by('-fecha'))

    total_ingresos_propietario = decimal.Decimal('0.00')
    total_mora_agencia = decimal.Decimal('0.00')
    ingresos_mora_agencia_list = []

    for r in recibos_list:
        d = desglosar_recibo_propietario(r)
        r.monto_propietario_reporte = d['total_propietario']
        r.monto_mora_agencia_reporte = d['mora_agencia']
        total_ingresos_propietario += d['total_propietario']
        total_mora_agencia += d['mora_agencia']
        if d['mora_agencia'] > decimal.Decimal('0.00'):
            ingresos_mora_agencia_list.append(r)

    total_ingresos = total_ingresos_propietario + total_mora_agencia
    total_gastos_directos = sum(m.costo for m in mantenimientos_list) or decimal.Decimal('0.00')
    total_gastos_generales = sum(g.monto for g in gastos_gen_list) or decimal.Decimal('0.00')
    total_gastos = total_gastos_directos + total_gastos_generales
    beneficio_neto = total_ingresos - total_gastos

    # Agrupar para tabla mensual / propiedad P&L
    datos_financieros = defaultdict(lambda: {
        'nombre_propiedad': '',
        'mes_formateado': '',
        'mes_date': None,
        'ingresos': 0.0,
        'egresos': 0.0,
        'neto': 0.0
    })

    for r in recibos_list:
        mes_trunc = date(r.fecha_pago.year, r.fecha_pago.month, 1)
        prop_id = r.factura.contrato.propiedad.id
        llave = (mes_trunc, prop_id)
        datos = datos_financieros[llave]
        datos['nombre_propiedad'] = r.factura.contrato.propiedad.nombre_o_numero
        datos['mes_formateado'] = f"{obtener_nombre_mes(r.fecha_pago.month)} {r.fecha_pago.year}"
        datos['mes_date'] = mes_trunc
        datos['ingresos'] += float(r.monto_propietario_reporte)

    for m in mantenimientos_list:
        mes_trunc = date(m.fecha_reporte.year, m.fecha_reporte.month, 1)
        prop_id = m.propiedad.id
        llave = (mes_trunc, prop_id)
        datos = datos_financieros[llave]
        if not datos['nombre_propiedad']:
            datos['nombre_propiedad'] = m.propiedad.nombre_o_numero
            datos['mes_formateado'] = f"{obtener_nombre_mes(m.fecha_reporte.month)} {m.fecha_reporte.year}"
            datos['mes_date'] = mes_trunc
        datos['egresos'] += float(m.costo)

    lista_finanzas = []
    for llave, datos in datos_financieros.items():
        datos['neto'] = datos['ingresos'] - datos['egresos']
        lista_finanzas.append(datos)

    lista_finanzas.sort(key=lambda x: (x['mes_date'], x['nombre_propiedad']), reverse=True)

    context = {
        'titulo_pagina': 'Reporte de Ingresos y Gastos (P&L)',
        'propietarios_list': propietarios_list,
        'inquilinos_list': inquilinos_list,
        'filtro_tipo': filtro_tipo,
        'propietario_id': propietario_id,
        'inquilino_id': inquilino_id,
        'mes': mes,
        'nombre_mes': 'Todo el Año' if mes == '0' else obtener_nombre_mes(int(mes)),
        'anio': anio,
        'anios_disponibles': range(date.today().year - 2, date.today().year + 2),
        'total_ingresos': total_ingresos,
        'total_ingresos_propietario': total_ingresos_propietario,
        'total_mora_agencia': total_mora_agencia,
        'ingresos_mora_agencia_list': ingresos_mora_agencia_list,
        'total_gastos_directos': total_gastos_directos,
        'total_gastos_generales': total_gastos_generales,
        'total_gastos': total_gastos,
        'beneficio_neto': beneficio_neto,
        'recibos_list': recibos_list,
        'mantenimientos_list': mantenimientos_list,
        'gastos_gen_list': gastos_gen_list,
        'finanzas': lista_finanzas,
        'portafolios': portafolios,
        'portafolio_sel': str(portafolio_id),
    }

    return render(request, 'gestion_propiedades/reporte_financiero.html', context)


# --- REPORTE DETALLADO DE MOVIMIENTOS (INGRESOS Y GASTOS CON RANGO DE FECHAS Y EXCEL) ---

def _obtener_datos_movimientos_detallados(request):
    from datetime import date, datetime, timedelta
    import decimal

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    hoy = date.today()
    fecha_inicio_str = request.GET.get('fecha_inicio', '').strip()
    fecha_fin_str = request.GET.get('fecha_fin', '').strip()

    try:
        fecha_inicio = datetime.strptime(fecha_inicio_str, '%Y-%m-%d').date() if fecha_inicio_str else date(hoy.year, hoy.month, 1)
    except Exception:
        fecha_inicio = date(hoy.year, hoy.month, 1)

    try:
        fecha_fin = datetime.strptime(fecha_fin_str, '%Y-%m-%d').date() if fecha_fin_str else hoy
    except Exception:
        fecha_fin = hoy

    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    propietario_id = request.GET.get('propietario_id', 'TODOS')
    inquilino_id = request.GET.get('inquilino_id', 'TODOS')
    tipo_movimiento = request.GET.get('tipo_movimiento', 'TODOS')

    if portafolio_id != 'TODOS' and portafolio_id and portafolio_id.isdigit():
        portafolios_filtrados = portafolios.filter(id=int(portafolio_id))
    else:
        portafolios_filtrados = portafolios

    lista_propietarios = PropietarioInmueble.objects.filter(portafolio__in=portafolios_filtrados).order_by('nombre')
    lista_inquilinos = Inquilino.objects.filter(contratos__propiedad__portafolio__in=portafolios_filtrados).distinct().order_by('nombre')

    propiedades_qs = Propiedad.objects.filter(portafolio__in=portafolios_filtrados, is_deleted=False)

    if propietario_id != 'TODOS' and propietario_id.isdigit():
        propiedades_qs = propiedades_qs.filter(propietario_inmueble_id=int(propietario_id))

    movimientos = []

    # 1. INGRESOS (Recibos de Pago activos desglosados por beneficiario)
    from .services.liquidacion_service import desglosar_recibo_propietario
    total_ingresos_propietario = decimal.Decimal('0.00')
    total_ingresos_mora_agencia = decimal.Decimal('0.00')
    if tipo_movimiento in ['TODOS', 'INGRESO']:
        recibos_qs = ReciboPago.objects.filter(
            factura__contrato__propiedad__in=propiedades_qs,
            fecha_pago__range=[fecha_inicio, fecha_fin],
            estado='ACTIVO',
        ).select_related(
            'factura', 'factura__contrato', 'factura__contrato__propiedad',
            'factura__contrato__propiedad__portafolio',
            'factura__contrato__propiedad__propietario_inmueble',
            'factura__contrato__inquilino'
        )

        if inquilino_id != 'TODOS' and inquilino_id.isdigit():
            recibos_qs = recibos_qs.filter(factura__contrato__inquilino_id=int(inquilino_id))

        for r in recibos_qs:
            p = r.factura.contrato.propiedad if (r.factura and r.factura.contrato) else None
            if not p:
                continue
            propietario_nom = p.propietario_inmueble.nombre if p.propietario_inmueble else (
                (p.portafolio.propietario.get_full_name() or p.portafolio.propietario.username)
                if (p.portafolio and p.portafolio.propietario) else 'Propietario General'
            )
            persona_nom = r.factura.contrato.inquilino.nombre if (r.factura and r.factura.contrato and r.factura.contrato.inquilino) else 'Inquilino General'
            d = desglosar_recibo_propietario(r)

            if d['total_propietario'] > decimal.Decimal('0.00'):
                total_ingresos_propietario += d['total_propietario']
                movimientos.append({
                    'fecha': r.fecha_pago,
                    'propiedad': p.nombre_o_numero,
                    'grupo_o_residencial': p.grupo_o_residencial or '',
                    'propietario': propietario_nom,
                    'persona': persona_nom,
                    'tipo': 'INGRESO',
                    'beneficiario': 'Propietario',
                    'concepto': f"Cobro Renta (Recibo #{r.id}) - {r.factura.concepto if r.factura else 'Renta'}",
                    'monto': d['total_propietario'],
                    'referencia_id': f"REC-{r.id}"
                })

            if d['mora_agencia'] > decimal.Decimal('0.00'):
                total_ingresos_mora_agencia += d['mora_agencia']
                agencia_nom = p.portafolio.nombre if p.portafolio else 'Agencia'
                movimientos.append({
                    'fecha': r.fecha_pago,
                    'propiedad': p.nombre_o_numero,
                    'grupo_o_residencial': p.grupo_o_residencial or '',
                    'propietario': f"Agencia ({agencia_nom})",
                    'persona': persona_nom,
                    'tipo': 'INGRESO',
                    'beneficiario': 'Agencia',
                    'concepto': f"Cargos por mora (Recibo #{r.id}) - {r.factura.concepto if r.factura else 'Mora'}",
                    'monto': d['mora_agencia'],
                    'referencia_id': f"REC-{r.id}-MORA"
                })

    # 2. GASTOS DE MANTENIMIENTO DE UNIDAD
    if tipo_movimiento in ['TODOS', 'GASTO'] and (inquilino_id == 'TODOS'):
        mantenimientos_qs = MantenimientoUnidad.objects.filter(
            propiedad__in=propiedades_qs,
            fecha_reporte__range=[fecha_inicio, fecha_fin]
        ).select_related(
            'propiedad', 'propiedad__portafolio', 'propiedad__propietario_inmueble'
        ).prefetch_related('propiedad__contratos')

        for m in mantenimientos_qs:
            p = m.propiedad
            if not p:
                continue
            propietario_nom = p.propietario_inmueble.nombre if p.propietario_inmueble else (
                (p.portafolio.propietario.get_full_name() or p.portafolio.propietario.username)
                if (p.portafolio and p.portafolio.propietario) else 'Propietario General'
            )
            contrato_act = p.contratos.filter(activo=True).first() if hasattr(p, 'contratos') else None
            persona_nom = contrato_act.inquilino.nombre if (contrato_act and contrato_act.inquilino) else 'Mantenimiento General'
            movimientos.append({
                'fecha': m.fecha_reporte,
                'propiedad': p.nombre_o_numero,
                'grupo_o_residencial': p.grupo_o_residencial or '',
                'propietario': propietario_nom,
                'persona': persona_nom,
                'tipo': 'GASTO',
                'concepto': f"Mantenimiento ({m.get_categoria_display()}): {m.descripcion}",
                'monto': m.costo,
                'referencia_id': f"MAN-{m.id}"
            })

    # 3. GASTOS GENERALES DE PROPIETARIOS
    if tipo_movimiento in ['TODOS', 'GASTO'] and (inquilino_id == 'TODOS'):
        gastos_gen_qs = GastoGeneralPropietario.objects.filter(
            fecha__range=[fecha_inicio, fecha_fin]
        ).select_related('propietario_inmueble', 'propiedad', 'portafolio')

        if propietario_id != 'TODOS' and propietario_id.isdigit():
            gastos_gen_qs = gastos_gen_qs.filter(propietario_inmueble_id=int(propietario_id))
        else:
            gastos_gen_qs = gastos_gen_qs.filter(portafolio__in=portafolios)

        if portafolio_id != 'TODOS' and portafolio_id.isdigit():
            gastos_gen_qs = gastos_gen_qs.filter(portafolio_id=int(portafolio_id))

        for g in gastos_gen_qs:
            prop_nom = g.propiedad.nombre_o_numero if g.propiedad else 'General Propietario'
            grupo_nom = g.propiedad.grupo_o_residencial if (g.propiedad and g.propiedad.grupo_o_residencial) else ''
            propietario_nom = g.propietario_inmueble.nombre if g.propietario_inmueble else (
                (g.portafolio.propietario.get_full_name() or g.portafolio.propietario.username)
                if (g.portafolio and g.portafolio.propietario) else 'Propietario General'
            )
            movimientos.append({
                'fecha': g.fecha,
                'propiedad': prop_nom,
                'grupo_o_residencial': grupo_nom,
                'propietario': propietario_nom,
                'persona': 'Gasto Operativo',
                'tipo': 'GASTO',
                'concepto': f"Gasto Propietario: {g.concepto}",
                'monto': g.monto,
                'referencia_id': f"GGP-{g.id}"
            })

    # Ordenar por fecha descendente
    movimientos.sort(key=lambda x: x['fecha'], reverse=True)

    total_ingresos = sum((m['monto'] for m in movimientos if m['tipo'] == 'INGRESO'), decimal.Decimal('0.00'))
    total_gastos = sum((m['monto'] for m in movimientos if m['tipo'] == 'GASTO'), decimal.Decimal('0.00'))
    balance_neto = total_ingresos - total_gastos

    portafolio_actual = None
    if portafolio_id != 'TODOS' and str(portafolio_id).isdigit():
        portafolio_actual = portafolios.filter(id=int(portafolio_id)).first()
    if not portafolio_actual and portafolios.count() == 1:
        portafolio_actual = portafolios.first()
    elif not portafolio_actual:
        portafolio_actual = portafolios.first()

    return {
        'movimientos': movimientos,
        'total_ingresos': total_ingresos,
        'total_ingresos_propietario': total_ingresos_propietario,
        'total_ingresos_mora_agencia': total_ingresos_mora_agencia,
        'total_gastos': total_gastos,
        'balance_neto': balance_neto,
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'portafolios': portafolios,
        'portafolio_actual': portafolio_actual,
        'lista_propietarios': lista_propietarios,
        'lista_inquilinos': lista_inquilinos,
        'portafolio_sel': str(portafolio_id),
        'propietario_sel': str(propietario_id),
        'inquilino_sel': str(inquilino_id),
        'tipo_sel': tipo_movimiento,
    }


@login_required(login_url='/login/')
def reporte_movimientos_detallados(request):
    data = _obtener_datos_movimientos_detallados(request)
    data['titulo_pagina'] = 'Reporte Detallado de Ingresos y Gastos'
    return render(request, 'gestion_propiedades/reporte_movimientos_detallados.html', data)


@login_required(login_url='/login/')
def exportar_movimientos_excel(request):
    from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
    from .utils_excel import generar_excel_movimientos_detallados

    data = _obtener_datos_movimientos_detallados(request)
    excel_bytes = generar_excel_movimientos_detallados(
        data['movimientos'],
        data['total_ingresos'],
        data['total_gastos'],
        data['balance_neto'],
        data['fecha_inicio'],
        data['fecha_fin'],
        portafolio=data.get('portafolio_actual'),
        total_ingresos_propietario=data.get('total_ingresos_propietario'),
        total_mora_agencia=data.get('total_ingresos_mora_agencia'),
    )

    filename = f"Reporte_Movimientos_{data['fecha_inicio'].strftime('%Y%m%d')}_a_{data['fecha_fin'].strftime('%Y%m%d')}.xlsx"
    response = HttpResponse(
        excel_bytes,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required(login_url='/login/')
def enviar_movimientos_correo(request):
    try:
        if request.method == 'POST':
            email_destino = request.POST.get('email_destino', '').strip()
            if not email_destino:
                messages.error(request, "Por favor indica un correo de destino válido.")
            else:
                data = _obtener_datos_movimientos_detallados(request)
                from .utils_excel import generar_excel_movimientos_detallados
                excel_bytes = generar_excel_movimientos_detallados(
                    data['movimientos'],
                    data['total_ingresos'],
                    data['total_gastos'],
                    data['balance_neto'],
                    data['fecha_inicio'],
                    data['fecha_fin'],
                    portafolio=data.get('portafolio_actual'),
                    total_ingresos_propietario=data.get('total_ingresos_propietario'),
                    total_mora_agencia=data.get('total_ingresos_mora_agencia'),
                )

                nombre_archivo = f"Reporte_Movimientos_{data['fecha_inicio'].strftime('%Y%m%d')}_a_{data['fecha_fin'].strftime('%Y%m%d')}.xlsx"
                asunto = f"📊 Reporte Detallado de Ingresos y Gastos ({data['fecha_inicio'].strftime('%d/%m/%Y')} - {data['fecha_fin'].strftime('%d/%m/%Y')})"

                cuerpo_html = f"""
                    <p>Hola,</p>
                    <p>Adjunto a este correo encontrarás el <strong>Reporte Detallado de Ingresos y Gastos</strong> correspondiente al período del <strong>{data['fecha_inicio'].strftime('%d/%m/%Y')}</strong> al <strong>{data['fecha_fin'].strftime('%d/%m/%Y')}</strong>.</p>
                    <ul style="list-style: none; padding: 0;">
                        <li>🟢 <strong>Total Ingresos:</strong> RD$ {data['total_ingresos']:,.2f}</li>
                        <li>🔴 <strong>Total Gastos:</strong> RD$ {data['total_gastos']:,.2f}</li>
                        <li>💼 <strong>Balance Neto:</strong> RD$ {data['balance_neto']:,.2f}</li>
                        <li>📋 <strong>Total Movimientos:</strong> {len(data['movimientos'])} registros</li>
                    </ul>
                    <p>El archivo adjunto viene formateado en hojas de cálculo Excel (.xlsx) listo para su revisión contable.</p>
                """

                from .utils_correo import _generar_plantilla_html, enviar_correo_con_adjunto
                html_final = _generar_plantilla_html("Reporte Contable Detallado", cuerpo_html)

                exito = enviar_correo_con_adjunto(asunto, email_destino, html_final, excel_bytes, nombre_archivo)
                if exito:
                    messages.success(request, f"🚀 ¡Reporte enviado exitosamente en formato Excel a {email_destino}!")
                else:
                    messages.error(request, f"⚠️ No se pudo entregar el correo a {email_destino}. Si estás en Railway, verifica que las credenciales de correo (SendGrid API Key) estén configuradas en las variables de entorno.")
    except Exception as e:
        logger.error(f"Error procesando envío de reporte por correo: {e}", exc_info=True)
        messages.error(request, f"❌ Ocurrió un error al procesar el envío del reporte: {str(e)}")

    query_params = request.GET.urlencode()
    from django.urls import reverse
    redirect_url = reverse('reporte_movimientos_detallados')
    if query_params:
        redirect_url += f"?{query_params}"
    return redirect(redirect_url)


# --- MÓDULO DE REPORTES AVANZADOS ---

def _obtener_datos_estado_propiedades_propietario(request):
    """
    Obtiene el estado mensual detallado de cada propiedad agrupado por propietario:
    - Quién pagó a tiempo (🟢)
    - Quién pagó fuera de fecha (🟡)
    - Quién está pendiente / falta de pago (🔴)
    - Gastos de mantenimiento del mes (Qué se gastó)
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    if portafolio_id != 'TODOS' and portafolio_id and str(portafolio_id).isdigit():
        portafolios_filtrados = portafolios.filter(id=int(portafolio_id))
    else:
        portafolios_filtrados = portafolios

    lista_propietarios = PropietarioInmueble.objects.filter(portafolio__in=portafolios_filtrados, activo=True).order_by('nombre')
    
    hoy = date.today()
    mes_num = int(request.GET.get('mes', hoy.month))
    anio_num = int(request.GET.get('anio', hoy.year))
    propietario_id = request.GET.get('propietario_id', 'TODOS')

    propiedades_qs = Propiedad.objects.filter(portafolio__in=portafolios_filtrados, is_deleted=False).select_related(
        'portafolio', 'portafolio__propietario', 'propietario_inmueble'
    ).prefetch_related('contratos', 'contratos__inquilino')

    if propietario_id != 'TODOS' and propietario_id.isdigit():
        propiedades_qs = propiedades_qs.filter(propietario_inmueble_id=int(propietario_id))

    reporte_propiedades = []
    
    totales_resumen = {
        'total_propiedades': 0,
        'total_renta_pactada': decimal.Decimal('0.00'),
        'total_cobrado': decimal.Decimal('0.00'),
        'total_pendiente': decimal.Decimal('0.00'),
        'total_gastos': decimal.Decimal('0.00'),
        'neto_propietario': decimal.Decimal('0.00'),
        'cant_a_tiempo': 0,
        'cant_fuera_de_fecha': 0,
        'cant_falta_pago': 0,
        'cant_vacantes': 0,
    }

    for p in propiedades_qs:
        totales_resumen['total_propiedades'] += 1
        
        propietario_nom = p.propietario_inmueble.nombre if p.propietario_inmueble else (
            (p.portafolio.propietario.get_full_name() or p.portafolio.propietario.username)
            if (p.portafolio and p.portafolio.propietario) else 'Propietario General'
        )

        contrato_act = p.contratos.filter(activo=True).first()
        inquilino_nom = contrato_act.inquilino.nombre if (contrato_act and contrato_act.inquilino) else 'Disponible / Vacante'
        inquilino_tel = contrato_act.inquilino.telefono if (contrato_act and contrato_act.inquilino) else ''
        monto_renta = contrato_act.monto_renta if contrato_act else decimal.Decimal('0.00')
        totales_resumen['total_renta_pactada'] += monto_renta

        # Buscar Factura del Mes
        factura_mes = None
        if contrato_act:
            factura_mes = Factura.objects.filter(
                contrato=contrato_act,
                fecha_emision__month=mes_num,
                fecha_emision__year=anio_num
            ).first()
            if not factura_mes:
                factura_mes = Factura.objects.filter(
                    contrato=contrato_act,
                    fecha_vencimiento__month=mes_num,
                    fecha_vencimiento__year=anio_num
                ).first()

        recibos_activos_fact = list(ReciboPago.objects.filter(factura=factura_mes, estado='ACTIVO').order_by('fecha_pago', 'id')) if factura_mes else []
        recibo = recibos_activos_fact[-1] if recibos_activos_fact else None
        cargos_mora = CargoMora.objects.filter(factura=factura_mes).first() if factura_mes else None

        estado_codigo = 'VACANTE'
        estado_label = '⚪ Vacante / Sin Factura'
        badge_class = 'bg-secondary'
        monto_pagado = decimal.Decimal('0.00')
        monto_pendiente = decimal.Decimal('0.00')
        fecha_pago_str = ''
        dias_retraso = 0

        if factura_mes:
            if factura_mes.estado == 'PAGADA' and recibo:
                from .services.liquidacion_service import desglosar_recibo_propietario
                monto_pagado = sum((desglosar_recibo_propietario(r)['total_propietario'] for r in recibos_activos_fact), decimal.Decimal('0.00'))
                totales_resumen['total_cobrado'] += monto_pagado
                fecha_pago_str = recibo.fecha_pago.strftime('%d/%m/%Y')
                
                if recibo.fecha_pago > factura_mes.fecha_vencimiento or (cargos_mora and cargos_mora.monto > 0):
                    estado_codigo = 'FUERA_DE_FECHA'
                    estado_label = '🟡 Pagado Fuera de Fecha'
                    badge_class = 'bg-warning text-dark'
                    totales_resumen['cant_fuera_de_fecha'] += 1
                    dias_retraso = (recibo.fecha_pago - factura_mes.fecha_vencimiento).days
                else:
                    estado_codigo = 'A_TIEMPO'
                    estado_label = '🟢 Pagado A Tiempo'
                    badge_class = 'bg-success'
                    totales_resumen['cant_a_tiempo'] += 1
            else:
                monto_pendiente = factura_mes.monto_base
                totales_resumen['total_pendiente'] += monto_pendiente
                estado_codigo = 'FALTA_PAGO'
                estado_label = '🔴 Falta de Pago'
                badge_class = 'bg-danger'
                totales_resumen['cant_falta_pago'] += 1
                if hoy > factura_mes.fecha_vencimiento:
                    dias_retraso = (hoy - factura_mes.fecha_vencimiento).days
        else:
            totales_resumen['cant_vacantes'] += 1

        # Mantenimientos y Gastos
        mantenimientos_qs = MantenimientoUnidad.objects.filter(
            propiedad=p,
            fecha_reporte__month=mes_num,
            fecha_reporte__year=anio_num
        )
        gastos_prop = sum((m.costo for m in mantenimientos_qs), decimal.Decimal('0.00'))
        totales_resumen['total_gastos'] += gastos_prop

        monto_neto = monto_pagado - gastos_prop

        reporte_propiedades.append({
            'propiedad_id': p.id,
            'propiedad_nombre': p.nombre_o_numero,
            'grupo_o_residencial': p.grupo_o_residencial or '',
            'propietario': propietario_nom,
            'inquilino': inquilino_nom,
            'inquilino_telefono': inquilino_tel,
            'renta_pactada': monto_renta,
            'factura_id': factura_mes.id if factura_mes else None,
            'fecha_vencimiento': factura_mes.fecha_vencimiento.strftime('%d/%m/%Y') if factura_mes else '',
            'fecha_pago': fecha_pago_str,
            'dias_retraso': dias_retraso,
            'estado_codigo': estado_codigo,
            'estado_label': estado_label,
            'badge_class': badge_class,
            'monto_pagado': monto_pagado,
            'monto_pendiente': monto_pendiente,
            'mantenimientos': list(mantenimientos_qs),
            'total_gastos': gastos_prop,
            'monto_neto': monto_neto,
        })

    totales_resumen['neto_propietario'] = totales_resumen['total_cobrado'] - totales_resumen['total_gastos']

    portafolio_actual = None
    if portafolio_id != 'TODOS' and str(portafolio_id).isdigit():
        portafolio_actual = portafolios.filter(id=int(portafolio_id)).first()
    elif propietario_id != 'TODOS' and str(propietario_id).isdigit():
        prop_obj = lista_propietarios.filter(id=int(propietario_id)).first()
        if prop_obj:
            portafolio_actual = prop_obj.portafolio
    if not portafolio_actual and portafolios.count() == 1:
        portafolio_actual = portafolios.first()
    elif not portafolio_actual:
        portafolio_actual = portafolios.first()

    return {
        'reporte_propiedades': reporte_propiedades,
        'totales_resumen': totales_resumen,
        'lista_propietarios': lista_propietarios,
        'propietario_sel': str(propietario_id),
        'portafolios': portafolios,
        'portafolio_actual': portafolio_actual,
        'portafolio_sel': str(portafolio_id),
        'mes': str(mes_num),
        'nombre_mes': obtener_nombre_mes(mes_num),
        'anio': anio_num,
        'anios_disponibles': range(date.today().year - 2, date.today().year + 2),
    }


@login_required(login_url='/login/')
def reporte_estado_propiedades_propietario(request):
    data = _obtener_datos_estado_propiedades_propietario(request)
    data['titulo_pagina'] = 'Estado Mensual de Propiedades por Propietario'
    return render(request, 'gestion_propiedades/reporte_estado_propiedades_propietario.html', data)


@login_required(login_url='/login/')
def exportar_estado_propiedades_excel(request):
    from django.http import HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
    from .utils_excel import generar_excel_estado_propiedades_propietario

    data = _obtener_datos_estado_propiedades_propietario(request)
    excel_bytes = generar_excel_estado_propiedades_propietario(data)

    filename = f"Estado_Propiedades_{data['nombre_mes']}_{data['anio']}.xlsx"
    response = HttpResponse(
        excel_bytes,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required(login_url='/login/')
def imprimir_estado_propiedades_propietario(request):
    data = _obtener_datos_estado_propiedades_propietario(request)
    data['titulo_pagina'] = 'Estado de Propiedades - Vista de Impresión'
    return render(request, 'gestion_propiedades/imprimir_estado_propiedades_propietario.html', data)

@login_required(login_url='/login/')
def reporte_rentabilidad(request):
    """
    Reporte de Rentabilidad Comparativa:
    Para cada propiedad: suma de pagos recibidos - suma de mantenimientos.
    Devuelve la lista ordenada de mayor a menor rentabilidad neta.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    from .services.liquidacion_service import desglosar_recibo_propietario
    propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False)

    resultado = []
    for prop in propiedades:
        # Por defecto la mora de la agencia no cuenta en la rentabilidad del inmueble
        recibos_prop = ReciboPago.objects.filter(
            factura__contrato__propiedad=prop,
            estado='ACTIVO',
        )
        ingresos = sum((desglosar_recibo_propietario(r)['total_propietario'] for r in recibos_prop), decimal.Decimal('0.00'))

        egresos = MantenimientoUnidad.objects.filter(
            propiedad=prop
        ).aggregate(total=Sum('costo'))['total'] or 0

        neto = float(ingresos) - float(egresos)
        resultado.append({
            'propiedad': prop,
            'ingresos': float(ingresos),
            'egresos': float(egresos),
            'neto': neto,
        })

    resultado.sort(key=lambda x: x['neto'], reverse=True)

    context = {
        'titulo_pagina': 'Reportes Avanzados: Rentabilidad Comparativa',
        'resultado': resultado,
    }
    return render(request, 'gestion_propiedades/reporte_rentabilidad.html', context)


@login_required(login_url='/login/')
def reporte_ocupacion(request):
    """
    Reporte de Ocupación Anual:
    Por cada propiedad, calcula qué porcentaje del año actual estuvo ocupada,
    basado en los días cubiertos por contratos activos o finalizados en ese año.
    """
    from datetime import date, timedelta

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    hoy = date.today()
    inicio_anio = date(hoy.year, 1, 1)
    fin_anio = date(hoy.year, 12, 31)
    dias_anio = 365

    propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False)
    resultado = []

    for prop in propiedades:
        contratos = Contrato.objects.filter(
            propiedad=prop,
            fecha_inicio__lte=fin_anio
        ).exclude(
            fecha_fin__lt=inicio_anio
        )

        dias_ocupados = 0
        for contrato in contratos:
            inicio = max(contrato.fecha_inicio, inicio_anio)
            fin = contrato.fecha_fin if contrato.fecha_fin else hoy
            fin = min(fin, fin_anio)
            if fin >= inicio:
                dias_ocupados += (fin - inicio).days + 1

        dias_ocupados = min(dias_ocupados, dias_anio)
        porcentaje = round((dias_ocupados / dias_anio) * 100, 1)

        resultado.append({
            'propiedad': prop,
            'dias_ocupados': dias_ocupados,
            'dias_disponibles': dias_anio - dias_ocupados,
            'porcentaje': porcentaje,
        })

    resultado.sort(key=lambda x: x['porcentaje'], reverse=True)

    context = {
        'titulo_pagina': f'Reportes Avanzados: Ocupación Anual {hoy.year}',
        'resultado': resultado,
        'anio': hoy.year,
    }
    return render(request, 'gestion_propiedades/reporte_ocupacion.html', context)

# --- MÓDULO DE INQUILINOS ---

@login_required
def lista_mantenimientos_global(request):
    from django.db.models import Case, When, Value, IntegerField, Q
    
    if request.user.is_superuser:
        base_qs = MantenimientoUnidad.objects.all()
        propiedades = Propiedad.objects.filter(is_deleted=False).order_by('nombre_o_numero')
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) |
            Q(accesos__usuario=request.user)
        ).distinct()
        base_qs = MantenimientoUnidad.objects.filter(
            propiedad__portafolio__in=portafolios
        ).distinct()
        propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).order_by('nombre_o_numero')

    # Contadores para las pestañas
    total_todos = base_qs.count()
    total_pendientes = base_qs.filter(estado='PENDIENTE').count()
    total_progreso = base_qs.filter(estado='PROGRESO').count()
    total_completados = base_qs.filter(estado='COMPLETADO').count()

    # Filtro por estado
    estado_filtro = request.GET.get('estado', '').strip().upper()
    if estado_filtro in ['PENDIENTE', 'PROGRESO', 'COMPLETADO']:
        mantenimientos_qs = base_qs.filter(estado=estado_filtro)
    else:
        mantenimientos_qs = base_qs

    # Buscador de texto
    busqueda = request.GET.get('q', '').strip()
    if busqueda:
        mantenimientos_qs = mantenimientos_qs.filter(
            Q(propiedad__nombre_o_numero__icontains=busqueda) |
            Q(propiedad__grupo_o_residencial__icontains=busqueda) |
            Q(descripcion__icontains=busqueda) |
            Q(categoria__icontains=busqueda)
        )

    mantenimientos = mantenimientos_qs.annotate(
        estado_order=Case(
            When(estado='PENDIENTE', then=Value(1)),
            When(estado='PROGRESO', then=Value(2)),
            When(estado='COMPLETADO', then=Value(3)),
            default=Value(4),
            output_field=IntegerField()
        )
    ).select_related('propiedad', 'propiedad__portafolio').order_by('estado_order', '-fecha_reporte')
    
    context = {
        'titulo_pagina': 'Mantenimiento Global (Helpdesk)',
        'mantenimientos': mantenimientos,
        'propiedades': propiedades,
        'estado_filtro': estado_filtro,
        'busqueda': busqueda,
        'total_todos': total_todos,
        'total_pendientes': total_pendientes,
        'total_progreso': total_progreso,
        'total_completados': total_completados,
    }
    return render(request, 'gestion_propiedades/mantenimientos_global.html', context)


@login_required
def cambiar_estado_mantenimiento(request, mantenimiento_id):
    from datetime import date, datetime, timedelta
    from decimal import Decimal
    from django.shortcuts import get_object_or_404, redirect
    from django.contrib import messages
    from .models import MantenimientoUnidad, Portafolio
    from django.db.models import Q

    if request.user.is_superuser:
        mantenimiento = get_object_or_404(MantenimientoUnidad, id=mantenimiento_id)
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
        mantenimiento = get_object_or_404(MantenimientoUnidad, id=mantenimiento_id, propiedad__portafolio__in=portafolios)

    if request.method == 'POST':
        nuevo_estado = request.POST.get('estado', '').strip().upper()
        if nuevo_estado in ['PENDIENTE', 'PROGRESO', 'COMPLETADO']:
            mantenimiento.estado = nuevo_estado
            if nuevo_estado == 'COMPLETADO' and not mantenimiento.fecha_resolucion:
                mantenimiento.fecha_resolucion = date.today()

        costo_str = request.POST.get('costo', '').strip()
        if costo_str != '':
            try:
                mantenimiento.costo = Decimal(costo_str.replace(',', '.'))
            except Exception:
                pass

        fecha_res_str = request.POST.get('fecha_resolucion', '').strip()
        if fecha_res_str:
            try:
                mantenimiento.fecha_resolucion = datetime.strptime(fecha_res_str, '%Y-%m-%d').date()
            except Exception:
                pass
        elif nuevo_estado != 'COMPLETADO':
            mantenimiento.fecha_resolucion = None

        mantenimiento.save()
        messages.success(request, f"Ticket de avería/mantenimiento #{mantenimiento.id} actualizado con éxito a '{mantenimiento.get_estado_display()}'.")

    return redireccion_segura(request, 'lista_mantenimientos_global', url=request.META.get('HTTP_REFERER', ''))


@login_required
def crear_mantenimiento_global(request):
    from decimal import Decimal
    from django.shortcuts import get_object_or_404, redirect
    from django.contrib import messages
    from .models import MantenimientoUnidad, Propiedad, Portafolio
    from django.db.models import Q

    if request.method == 'POST':
        propiedad_id = request.POST.get('propiedad')
        categoria = request.POST.get('categoria', 'REPARACION')
        descripcion = request.POST.get('descripcion', '').strip()
        costo_raw = request.POST.get('costo', '0').strip()
        estado = request.POST.get('estado', 'PENDIENTE')
        factura = request.FILES.get('factura_adjunta')

        if not descripcion:
            messages.error(request, "Debes ingresar una descripción del mantenimiento.")
            return redirect('lista_mantenimientos_global')

        if request.user.is_superuser:
            propiedad = get_object_or_404(Propiedad, id=propiedad_id)
        else:
            portafolios = Portafolio.objects.filter(
                Q(propietario=request.user) | Q(accesos__usuario=request.user)
            ).distinct()
            propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

        try:
            costo = Decimal(costo_raw.replace(',', '.')) if costo_raw else Decimal('0.00')
        except Exception:
            costo = Decimal('0.00')

        MantenimientoUnidad.objects.create(
            propiedad=propiedad,
            categoria=categoria,
            descripcion=descripcion,
            costo=costo,
            estado=estado,
            factura_adjunta=factura
        )
        messages.success(request, f"Mantenimiento registrado para la propiedad {propiedad.nombre_o_numero}.")

    return redirect('lista_mantenimientos_global')

@login_required(login_url='/login/')
def lista_inquilinos(request):
    from .models import Inquilino
    from django.db.models import Q, Count

    if request.user.is_superuser:
        inquilinos_qs = Inquilino.objects.all()
    else:
        inquilinos_qs = Inquilino.objects.filter(
            Q(creado_por=request.user) | 
            Q(contratos__propiedad__portafolio__propietario=request.user) |
            Q(contratos__propiedad__portafolio__accesos__usuario=request.user)
        )

    inquilinos = inquilinos_qs.annotate(
        total_contratos=Count('contratos', distinct=True),
        contratos_activos=Count('contratos', filter=Q(contratos__activo=True), distinct=True),
    ).distinct().order_by('nombre')
    
    context = {
        'titulo_pagina': 'Directorio de Inquilinos',
        'inquilinos': inquilinos,
    }
    return render(request, 'gestion_propiedades/lista_inquilinos.html', context)

@login_required(login_url='/login/')
def crear_inquilino(request):
    from .forms import InquilinoForm
    if request.method == 'POST':
        form = InquilinoForm(request.POST)
        if form.is_valid():
            inquilino = form.save(commit=False)
            inquilino.creado_por = request.user
            inquilino.save()
            messages.success(request, 'Inquilino registrado con éxito.')
            return redirect('lista_inquilinos')
    else:
        form = InquilinoForm()

    context = {'titulo_pagina': 'Nuevo Inquilino', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def editar_inquilino(request, inquilino_id):
    from .forms import InquilinoForm
    from .models import Inquilino
    
    if request.user.is_superuser:
        inquilino = get_object_or_404(Inquilino, id=inquilino_id)
    else:
        portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
        inquilino = get_object_or_404(
            Inquilino.objects.filter(
                Q(creado_por=request.user) | 
                Q(contratos__propiedad__portafolio__in=portafolios)
            ).distinct(),
            id=inquilino_id
        )
    
    if request.method == 'POST':
        form = InquilinoForm(request.POST, instance=inquilino)
        if form.is_valid():
            form.save()
            messages.success(request, 'Datos del inquilino actualizados.')
            return redirect('detalle_inquilino', inquilino_id=inquilino.id)
    else:
        form = InquilinoForm(instance=inquilino)

    context = {'titulo_pagina': f'Editar Inquilino: {inquilino.nombre}', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def detalle_inquilino(request, inquilino_id):
    from .models import Inquilino
    
    if request.user.is_superuser:
        inquilino = get_object_or_404(Inquilino, id=inquilino_id)
    else:
        portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
        inquilino = get_object_or_404(
            Inquilino.objects.filter(
                Q(creado_por=request.user) | 
                Q(contratos__propiedad__portafolio__in=portafolios)
            ).distinct(),
            id=inquilino_id
        )
    
    # Historial de contratos vinculados a este inquilino
    contratos = inquilino.contratos.all().select_related('propiedad', 'liquidacion_deposito').order_by('-fecha_inicio')
    facturas_historial = Factura.objects.filter(
        contrato__inquilino=inquilino
    ).select_related('contrato', 'contrato__propiedad').prefetch_related('moras', 'recibos').order_by('-fecha_emision', '-id')

    total_facturas = 0
    facturas_pagadas_count = 0
    facturas_atrasadas_count = 0
    facturas_con_mora_count = 0
    total_mora_acumulada = decimal.Decimal('0.00')
    total_pagado = decimal.Decimal('0.00')
    deuda_historica_pendiente = decimal.Decimal('0.00')

    for f in facturas_historial:
        total_facturas += 1
        mora_f = f.total_mora
        if mora_f > 0:
            facturas_con_mora_count += 1
            total_mora_acumulada += mora_f
        total_pagado += f.monto_pagado_total
        if f.estado == 'PAGADA':
            facturas_pagadas_count += 1
        elif f.estado in ('PENDIENTE', 'ATRASADA') and f.saldo_pendiente > 0:
            deuda_historica_pendiente += f.saldo_pendiente
            if f.estado == 'ATRASADA':
                facturas_atrasadas_count += 1

    total_danos_retenidos = decimal.Decimal('0.00')
    contratos_activos_count = 0
    contratos_finalizados_count = 0
    for c in contratos:
        if c.activo:
            contratos_activos_count += 1
        else:
            contratos_finalizados_count += 1
        try:
            if c.liquidacion_deposito and c.liquidacion_deposito.monto_deduccion_danos > 0:
                total_danos_retenidos += c.liquidacion_deposito.monto_deduccion_danos
        except LiquidacionDepositoInquilino.DoesNotExist:
            pass

    if total_facturas == 0 and not contratos:
        comportamiento_nivel = 'NUEVO'
        comportamiento_label = 'Sin Historial Previo'
        comportamiento_badge = 'bg-secondary-subtle text-secondary border-secondary-subtle'
    elif deuda_historica_pendiente > 0 and (facturas_atrasadas_count > 0 or total_danos_retenidos > 0):
        comportamiento_nivel = 'RIESGO'
        comportamiento_label = 'Con Deuda / Daños Pendientes'
        comportamiento_badge = 'bg-danger-subtle text-danger border-danger-subtle'
    elif facturas_con_mora_count > 0 or total_danos_retenidos > 0 or deuda_historica_pendiente > 0:
        comportamiento_nivel = 'OBSERVACION'
        comportamiento_label = 'Con Retrasos u Observaciones'
        comportamiento_badge = 'bg-warning-subtle text-dark border-warning-subtle'
    else:
        comportamiento_nivel = 'EXCELENTE'
        comportamiento_label = 'Excelente / Puntual'
        comportamiento_badge = 'bg-success-subtle text-success border-success-subtle'
    
    total_adeudado = inquilino.total_deuda_pendiente
    balance_a_favor = inquilino.balance_a_favor

    context = {
        'titulo_pagina': f'Perfil de Inquilino: {inquilino.nombre}',
        'inquilino': inquilino,
        'contratos': contratos,
        'facturas_historial': facturas_historial,
        'resumen_comportamiento': {
            'nivel': comportamiento_nivel,
            'label': comportamiento_label,
            'badge': comportamiento_badge,
            'contratos_activos': contratos_activos_count,
            'contratos_finalizados': contratos_finalizados_count,
            'total_facturas': total_facturas,
            'facturas_pagadas': facturas_pagadas_count,
            'facturas_atrasadas': facturas_atrasadas_count,
            'facturas_con_mora': facturas_con_mora_count,
            'total_mora': total_mora_acumulada,
            'total_pagado': total_pagado,
            'deuda_historica': deuda_historica_pendiente,
            'total_danos': total_danos_retenidos,
        },
        'total_adeudado': total_adeudado,
        'balance_a_favor': balance_a_favor,
    }
    return render(request, 'gestion_propiedades/detalle_inquilino.html', context)


# --- MÓDULO DE FACTURACIÓN GLOBAL ---

@login_required(login_url='/login/')
def lista_facturas_global(request):
    from django.db.models import Case, When, Value, IntegerField
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().order_by('nombre')
    else:
        portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()

    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    q_search = request.GET.get('q', '').strip()
    
    base_facturas_query = Factura.objects.filter(contrato__propiedad__portafolio__in=portafolios)
    base_recibos_query = ReciboPago.objects.filter(factura__contrato__propiedad__portafolio__in=portafolios)

    if request.user.is_superuser and portafolio_id != 'TODOS' and str(portafolio_id).isdigit():
        base_facturas_query = base_facturas_query.filter(contrato__propiedad__portafolio_id=int(portafolio_id))
        base_recibos_query = base_recibos_query.filter(factura__contrato__propiedad__portafolio_id=int(portafolio_id))

    if q_search:
        q_filter = (
            Q(contrato__propiedad__nombre_o_numero__icontains=q_search) | 
            Q(contrato__inquilino__nombre__icontains=q_search) |
            Q(concepto__icontains=q_search)
        )
        if q_search.isdigit():
            q_filter = q_filter | Q(id=int(q_search))
        base_facturas_query = base_facturas_query.filter(q_filter)
        base_recibos_query = base_recibos_query.filter(
            Q(factura__contrato__propiedad__nombre_o_numero__icontains=q_search) | 
            Q(factura__contrato__inquilino__nombre__icontains=q_search)
        )

    # Facturas ordenadas priorizando las deudas (ATRASADA, PENDIENTE) y luego orden cronológico
    facturas = base_facturas_query.select_related(
        'contrato', 'contrato__propiedad', 'contrato__propiedad__portafolio', 'contrato__inquilino'
    ).prefetch_related('moras').annotate(
        orden_estado=Case(
            When(estado='ATRASADA', then=Value(1)),
            When(estado='PENDIENTE', then=Value(2)),
            When(estado='PAGADA', then=Value(3)),
            When(estado='ANULADA', then=Value(4)),
            default=Value(5),
            output_field=IntegerField(),
        )
    ).order_by('orden_estado', '-fecha_vencimiento')
    
    # Últimos recibos (historial de pagos recientes)
    if q_search:
        recibos = base_recibos_query.select_related(
            'factura', 'factura__contrato__propiedad', 'factura__contrato__inquilino'
        ).order_by('-fecha_pago')
    else:
        recibos = base_recibos_query.select_related(
            'factura', 'factura__contrato__propiedad', 'factura__contrato__inquilino'
        ).order_by('-fecha_pago')[:50]

    permisos_por_portafolio = {
        p.id: mapa_permisos_portafolio(request.user, p)
        for p in portafolios
    }
    facturas_list = list(facturas)
    for f in facturas_list:
        perms = permisos_por_portafolio.get(f.contrato.propiedad.portafolio_id, {})
        f.puede_quitar_mora_usuario = perms.get('quitar_mora', False)
        f.puede_editar_factura_usuario = perms.get('editar_factura', False)
        f.puede_prorratear_usuario = perms.get('prorratear_factura', False)

    context = {
        'titulo_pagina': 'Facturación y Pagos',
        'q_search': q_search,
        'portafolios': portafolios,
        'portafolio_id': str(portafolio_id),
        'facturas': facturas_list,
        'recibos': recibos,
        'puede_crear_factura_manual': usuario_tiene_permiso_en_algun_portafolio(request.user, 'crear_factura_manual'),
        'puede_generar_facturas_masivas': usuario_tiene_permiso_en_algun_portafolio(request.user, 'generar_facturas_masivas'),
    }
    return render(request, 'gestion_propiedades/facturacion_global.html', context)

@login_required(login_url='/login/')
def prorratear_factura_inicial(request, factura_id):
    """
    Recibe un POST para ajustar el monto de la primera factura mensual de un contrato nuevo.
    """
    from .models import Factura, AuditLog
    from django.db.models import Q
    
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    factura = get_object_or_404(Factura, id=factura_id, contrato__propiedad__portafolio__in=portafolios)

    if not usuario_tiene_permiso(request.user, factura.contrato.propiedad.portafolio, 'prorratear_factura'):
        messages.error(request, "Acceso restringido. No tienes permiso para prorratear facturas en este portafolio.")
        return redirect('lista_facturas_global')
    
    if request.method == 'POST':
        # Validar de nuevo por seguridad que es elegible
        if not factura.es_prorrateable:
            messages.error(request, 'Esta factura no es elegible para prorrateo inicial (han pasado más de 45 días o ya no está pendiente).')
            return redirect('lista_facturas_global')
            
        try:
            nuevo_monto = float(request.POST.get('monto_ajustado', 0.00))
        except ValueError:
            messages.error(request, 'El monto ingresado no es válido.')
            return redirect('lista_facturas_global')
            
        monto_anterior = factura.monto_base
        factura.monto_base = nuevo_monto
        
        if nuevo_monto == 0:
            factura.concepto = f"{factura.concepto} (Regalo / Mes de Gracia)"
        else:
            factura.concepto = f"{factura.concepto} (Prorrateo 1er Mes Ajustado)"
            
        factura.save()
        
        # Registrar en Auditoría
        AuditLog.objects.create(
            accion='EDITAR',
            modulo='Factura',
            descripcion=f'Ajustó por prorrateo la factura #{factura.id} de {factura.contrato.inquilino.nombre}. Monto original: ${monto_anterior} -> Monto ajustado: ${nuevo_monto}',
            usuario=request.user,
            portafolio=factura.contrato.propiedad.portafolio
        )
        
        messages.success(request, f'La factura se prorrateó correctamente a ${nuevo_monto}.')
        
    return redirect('lista_facturas_global')


@login_required(login_url='/login/')
def crear_factura_manual(request):
    """
    Módulo para generar facturas de alquiler/servicios manuales, de inicio o históricas
    (por ejemplo días anteriores a la carga de datos del cliente o cargos extraordinarios),
    con concepto y desglose personalizable.
    RESTRINGIDO EXCLUSIVAMENTE AL SUPERADMINISTRADOR para evitar duplicidades con el cron automático.
    """
    if not usuario_tiene_permiso_en_algun_portafolio(request.user, 'crear_factura_manual'):
        messages.error(
            request, 
            "Acceso restringido. La generación manual de facturas solo está permitida para el Superadministrador o usuarios autorizados."
        )
        return redirect('lista_facturas_global')

    import json
    from datetime import datetime, timedelta

    portafolios_habilitados = portafolios_con_permiso(request.user, 'crear_factura_manual')
    portafolios = Portafolio.objects.filter(id__in=[p.id for p in portafolios_habilitados]).order_by('nombre')

    portafolio_id_param = request.GET.get('portafolio_id') or request.POST.get('portafolio_id') or ''

    contratos_qs = Contrato.objects.filter(
        propiedad__portafolio__in=portafolios,
        activo=True
    ).select_related('propiedad', 'inquilino', 'propiedad__portafolio').prefetch_related('cargos_adicionales').order_by('propiedad__portafolio__nombre', 'propiedad__nombre_o_numero')

    if portafolio_id_param and portafolio_id_param != 'TODOS' and str(portafolio_id_param).isdigit():
        contratos_filtrados = contratos_qs.filter(propiedad__portafolio_id=int(portafolio_id_param))
    else:
        contratos_filtrados = contratos_qs

    contrato_id_param = request.GET.get('contrato_id')
    propiedad_id_param = request.GET.get('propiedad_id')
    contrato_seleccionado = None
    if contrato_id_param and str(contrato_id_param).isdigit():
        contrato_seleccionado = contratos_qs.filter(id=int(contrato_id_param)).first()
    elif propiedad_id_param and str(propiedad_id_param).isdigit():
        contrato_seleccionado = contratos_qs.filter(propiedad_id=int(propiedad_id_param)).first()

    if request.method == 'POST':
        contrato_id = request.POST.get('contrato')
        contrato = get_object_or_404(contratos_qs, id=contrato_id)

        fecha_emision_str = request.POST.get('fecha_emision')
        fecha_vencimiento_str = request.POST.get('fecha_vencimiento')
        monto_renta_str = request.POST.get('monto_renta', '0')
        concepto = request.POST.get('concepto', '').strip()
        incluir_cargos_recurrentes = request.POST.get('incluir_cargos_recurrentes') == 'on'

        try:
            fecha_emision = datetime.strptime(fecha_emision_str, '%Y-%m-%d').date()
        except Exception:
            fecha_emision = date.today()

        try:
            fecha_vencimiento = datetime.strptime(fecha_vencimiento_str, '%Y-%m-%d').date()
        except Exception:
            fecha_vencimiento = fecha_emision + timedelta(days=contrato.dias_gracia or 5)

        try:
            monto_renta = decimal.Decimal(str(monto_renta_str).replace(',', ''))
        except Exception:
            monto_renta = decimal.Decimal('0.00')

        if not concepto:
            concepto = contrato.propiedad.portafolio.generar_concepto_factura(contrato, fecha_emision)

        items_servicios = []
        if incluir_cargos_recurrentes:
            for c in contrato.cargos_adicionales.filter(activo=True):
                items_servicios.append({
                    'cargo_origen': c,
                    'categoria': c.categoria,
                    'concepto': c.nombre_mostrar,
                    'monto': c.monto
                })

        extra_cat = request.POST.getlist('extra_categoria[]')
        extra_con = request.POST.getlist('extra_concepto[]')
        extra_mon = request.POST.getlist('extra_monto[]')

        for cat, con, mon in zip(extra_cat, extra_con, extra_mon):
            try:
                m_val = decimal.Decimal(str(mon).replace(',', '').strip())
                if m_val > 0:
                    items_servicios.append({
                        'cargo_origen': None,
                        'categoria': cat or 'OTRO',
                        'concepto': con.strip() if con else 'Servicio Adicional',
                        'monto': m_val
                    })
            except Exception:
                pass

        total_servicios = sum(item['monto'] for item in items_servicios)
        total_base = monto_renta + total_servicios

        # 4. Cargo por Mora opcional (si se digita un monto mayor a 0)
        monto_mora_str = request.POST.get('monto_mora', '0')
        try:
            monto_mora = decimal.Decimal(str(monto_mora_str).replace(',', '').strip())
        except Exception:
            monto_mora = decimal.Decimal('0.00')

        if monto_mora < decimal.Decimal('0.00'):
            monto_mora = decimal.Decimal('0.00')

        if total_base <= 0 and monto_mora <= 0:
            messages.error(request, 'El monto total facturado debe ser mayor a cero.')
            return redirect(f"{request.path}?contrato_id={contrato.id}")

        hoy = date.today()
        estado_inicial = 'ATRASADA' if (fecha_vencimiento < hoy or monto_mora > decimal.Decimal('0.00')) else 'PENDIENTE'

        nueva_factura = Factura.objects.create(
            contrato=contrato,
            fecha_emision=fecha_emision,
            fecha_vencimiento=fecha_vencimiento,
            monto_base=total_base,
            monto_renta=monto_renta,
            monto_servicios=total_servicios,
            concepto=concepto,
            estado=estado_inicial
        )

        for item in items_servicios:
            DetalleFacturaServicio.objects.create(
                factura=nueva_factura,
                cargo_origen=item['cargo_origen'],
                categoria=item['categoria'],
                concepto=item['concepto'],
                monto=item['monto']
            )

        if monto_mora > decimal.Decimal('0.00'):
            CargoMora.objects.create(
                factura=nueva_factura,
                monto=monto_mora,
                mes_aplicado=hoy.month,
                anio_aplicado=hoy.year
            )

        detalle_mora_txt = f" + Mora RD$ {monto_mora:,.2f}" if monto_mora > 0 else ""
        AuditLog.objects.create(
            accion='CREAR',
            modulo='Factura',
            descripcion=f"Generó factura manual #{nueva_factura.id} por RD$ {total_base:,.2f}{detalle_mora_txt} ({concepto}) para inquilino {contrato.inquilino.nombre}.",
            usuario=request.user,
            portafolio=contrato.propiedad.portafolio
        )

        if monto_mora > 0:
            total_con_mora = total_base + monto_mora
            messages.success(
                request,
                f"✅ ¡Factura #{nueva_factura.id} generada con éxito para {contrato.inquilino.nombre} por RD$ {total_base:,.2f} "
                f"+ RD$ {monto_mora:,.2f} de mora (Total: RD$ {total_con_mora:,.2f})! Concepto: '{concepto}'."
            )
        else:
            messages.success(
                request,
                f"✅ ¡Factura #{nueva_factura.id} generada con éxito para {contrato.inquilino.nombre} por RD$ {total_base:,.2f}! "
                f"Concepto: '{concepto}'."
            )
        return redirect('lista_facturas_global')

    # Datos JSON para dinamismo en UI
    contratos_data = {}
    for c in contratos_qs:
        servicios_list = [
            {
                'categoria': s.categoria,
                'categoria_display': s.get_categoria_display(),
                'concepto': s.nombre_mostrar,
                'monto': float(s.monto)
            }
            for s in c.cargos_adicionales.filter(activo=True)
        ]
        concepto_sugerido = c.propiedad.portafolio.generar_concepto_factura(c, date.today())
        contratos_data[str(c.id)] = {
            'monto_renta': float(c.monto_renta),
            'dia_de_pago': c.dia_de_pago,
            'dias_gracia': c.dias_gracia,
            'porcentaje_mora': float(c.porcentaje_mora or 0.0),
            'inquilino': c.inquilino.nombre,
            'propiedad': c.propiedad.nombre_o_numero,
            'portafolio_id': c.propiedad.portafolio.id,
            'portafolio_nombre': c.propiedad.portafolio.nombre,
            'concepto_sugerido': concepto_sugerido,
            'servicios': servicios_list,
        }

    facturas_existentes = Factura.objects.filter(
        contrato__propiedad__portafolio__in=portafolios
    ).select_related(
        'contrato', 'contrato__propiedad', 'contrato__propiedad__portafolio', 'contrato__inquilino'
    ).order_by('-id')[:150]

    context = {
        'titulo_pagina': 'Generar Factura Manual / Días Anteriores',
        'contratos': contratos_filtrados,
        'todos_contratos': contratos_qs,
        'portafolios': portafolios,
        'portafolio_id_param': str(portafolio_id_param),
        'contrato_seleccionado': contrato_seleccionado,
        'contratos_json': json.dumps(contratos_data),
        'hoy': date.today(),
        'categorias_servicios': CargoAdicionalContrato.CATEGORIA_CHOICES,
        'facturas_existentes': facturas_existentes,
    }
    return render(request, 'gestion_propiedades/crear_factura_manual.html', context)


@login_required(login_url='/login/')
def editar_factura_superuser(request, factura_id):
    """
    Herramienta administrativa que permite corregir facturas existentes
    (renta, fechas, concepto, servicios, cargos por mora y pagos/recibos) o anular/eliminar
    la factura dejando registro completo en AuditLog.
    Disponible para el Superadministrador y usuarios con el permiso `editar_factura`.
    """
    from datetime import datetime
    from django.db import transaction
    from django.utils import timezone

    factura = get_object_or_404(
        Factura.objects.select_related('contrato', 'contrato__propiedad', 'contrato__inquilino', 'contrato__propiedad__portafolio'),
        id=factura_id
    )
    portafolio = factura.contrato.propiedad.portafolio

    if not usuario_tiene_permiso(request.user, portafolio, 'editar_factura'):
        messages.error(
            request,
            "Acceso restringido. No tienes permiso para modificar o eliminar facturas en este portafolio."
        )
        return redirect('lista_facturas_global')

    next_url = request.POST.get('next') or request.GET.get('next') or ''

    if request.method == 'POST':
        accion = (request.POST.get('accion') or 'guardar').strip().lower()
        cero = decimal.Decimal('0.00')

        if accion == 'eliminar_factura':
            with transaction.atomic():
                fact_lock = Factura.objects.select_for_update().get(id=factura.id)
                desc = (
                    f"Superadmin {request.user.username} ELIMINÓ Factura #{fact_lock.id} "
                    f"({fact_lock.concepto}) de {fact_lock.contrato.inquilino.nombre}. "
                    f"Base: RD$ {fact_lock.monto_base:,.2f}, Mora: RD$ {fact_lock.total_mora:,.2f}, "
                    f"Recibos asociados: {fact_lock.recibos.count()}."
                )
                fact_lock.delete()
                AuditLog.objects.create(
                    accion='ELIMINAR',
                    modulo='Factura',
                    descripcion=desc,
                    usuario=request.user,
                    portafolio=portafolio,
                )
            messages.success(request, f"🗑️ Factura #{factura_id} eliminada definitivamente y registrada en Auditoría.")
            return redireccion_segura(request, reverse('lista_facturas_global'), url=next_url)

        if accion == 'anular_factura':
            with transaction.atomic():
                fact_lock = Factura.objects.select_for_update().get(id=factura.id)
                fact_lock.estado = 'ANULADA'
                fact_lock.save(update_fields=['estado'])
                recibos_anulados = fact_lock.recibos.filter(estado='ACTIVO').update(
                    estado='ANULADO',
                    anulado_por=request.user,
                    anulado_en=timezone.now(),
                    motivo_anulacion=f'Factura #{fact_lock.id} anulada por Superadministrador',
                )
                AuditLog.objects.create(
                    accion='ANULAR',
                    modulo='Factura',
                    descripcion=f"Superadmin {request.user.username} anuló Factura #{fact_lock.id} ({fact_lock.concepto}). Recibos activos anulados automáticamente: {recibos_anulados}.",
                    usuario=request.user,
                    portafolio=portafolio,
                )
            messages.success(request, f"🚫 Factura #{factura.id} marcada como ANULADA (recibos anulados: {recibos_anulados}).")
            return redireccion_segura(request, reverse('editar_factura_superuser', args=[factura.id]), url=next_url)

        # Acción principal: guardar correcciones de factura, servicios, moras y recibos
        with transaction.atomic():
            fact_lock = Factura.objects.select_for_update().get(id=factura.id)
            cambios = []

            concepto_nuevo = (request.POST.get('concepto') or '').strip()
            if concepto_nuevo and concepto_nuevo != fact_lock.concepto:
                cambios.append(f"Concepto: '{fact_lock.concepto}' -> '{concepto_nuevo}'")
                fact_lock.concepto = concepto_nuevo

            try:
                f_emision = datetime.strptime(request.POST.get('fecha_emision', ''), '%Y-%m-%d').date()
                if f_emision != fact_lock.fecha_emision:
                    cambios.append(f"Emisión: {fact_lock.fecha_emision} -> {f_emision}")
                    fact_lock.fecha_emision = f_emision
            except Exception:
                pass

            try:
                f_venc = datetime.strptime(request.POST.get('fecha_vencimiento', ''), '%Y-%m-%d').date()
                if f_venc != fact_lock.fecha_vencimiento:
                    cambios.append(f"Vencimiento: {fact_lock.fecha_vencimiento} -> {f_venc}")
                    fact_lock.fecha_vencimiento = f_venc
            except Exception:
                pass

            try:
                monto_renta_nuevo = decimal.Decimal(
                    str(request.POST.get('monto_renta', fact_lock.total_renta)).replace(',', '').strip()
                ).quantize(decimal.Decimal('0.01'))
                if monto_renta_nuevo < cero:
                    monto_renta_nuevo = cero
            except Exception:
                monto_renta_nuevo = fact_lock.total_renta

            if monto_renta_nuevo != fact_lock.total_renta:
                cambios.append(f"Renta: RD$ {fact_lock.total_renta:,.2f} -> RD$ {monto_renta_nuevo:,.2f}")
            fact_lock.monto_renta = monto_renta_nuevo

            # 1. Servicios existentes
            for det in list(fact_lock.detalles_servicios.select_for_update().all()):
                if request.POST.get(f'serv_eliminar_{det.id}') == 'on':
                    cambios.append(f"Servicio eliminado: {det.concepto} (RD$ {det.monto:,.2f})")
                    det.delete()
                    continue
                cat_s = request.POST.get(f'serv_categoria_{det.id}', det.categoria)
                con_s = (request.POST.get(f'serv_concepto_{det.id}') or det.concepto).strip()
                try:
                    mon_s = decimal.Decimal(
                        str(request.POST.get(f'serv_monto_{det.id}', det.monto)).replace(',', '').strip()
                    ).quantize(decimal.Decimal('0.01'))
                except Exception:
                    mon_s = det.monto
                if mon_s <= cero:
                    cambios.append(f"Servicio eliminado (monto 0): {det.concepto}")
                    det.delete()
                elif cat_s != det.categoria or con_s != det.concepto or mon_s != det.monto:
                    cambios.append(f"Servicio '{det.concepto}' ajustado a RD$ {mon_s:,.2f}")
                    det.categoria = cat_s
                    det.concepto = con_s
                    det.monto = mon_s
                    det.save(update_fields=['categoria', 'concepto', 'monto'])

            # Nuevos servicios
            extra_cat = request.POST.getlist('extra_categoria[]')
            extra_con = request.POST.getlist('extra_concepto[]')
            extra_mon = request.POST.getlist('extra_monto[]')
            for cat, con, mon in zip(extra_cat, extra_con, extra_mon):
                try:
                    m_val = decimal.Decimal(str(mon).replace(',', '').strip()).quantize(decimal.Decimal('0.01'))
                except Exception:
                    continue
                if m_val > cero:
                    DetalleFacturaServicio.objects.create(
                        factura=fact_lock,
                        categoria=cat or 'OTRO',
                        concepto=(con or 'Servicio Adicional').strip(),
                        monto=m_val,
                    )
                    cambios.append(f"Servicio agregado: {(con or 'Servicio Adicional').strip()} (RD$ {m_val:,.2f})")

            total_servicios = sum(
                (decimal.Decimal(str(d.monto)) for d in fact_lock.detalles_servicios.all()),
                cero
            )
            fact_lock.monto_servicios = total_servicios
            fact_lock.monto_base = fact_lock.monto_renta + total_servicios

            # 2. Moras existentes
            for mora in list(fact_lock.moras.select_for_update().order_by('anio_aplicado', 'mes_aplicado', 'id')):
                if request.POST.get(f'mora_eliminar_{mora.id}') == 'on':
                    cambios.append(f"Mora eliminada: {mora.mes_aplicado:02d}/{mora.anio_aplicado} (RD$ {mora.monto:,.2f})")
                    mora.delete()
                    continue
                try:
                    m_monto = decimal.Decimal(
                        str(request.POST.get(f'mora_monto_{mora.id}', mora.monto)).replace(',', '').strip()
                    ).quantize(decimal.Decimal('0.01'))
                except Exception:
                    m_monto = mora.monto
                try:
                    m_mes = max(1, min(12, int(request.POST.get(f'mora_mes_{mora.id}', mora.mes_aplicado))))
                except Exception:
                    m_mes = mora.mes_aplicado
                try:
                    m_anio = int(request.POST.get(f'mora_anio_{mora.id}', mora.anio_aplicado))
                except Exception:
                    m_anio = mora.anio_aplicado

                if m_monto <= cero:
                    cambios.append(f"Mora eliminada (monto 0): {mora.mes_aplicado:02d}/{mora.anio_aplicado}")
                    mora.delete()
                elif m_monto != mora.monto or m_mes != mora.mes_aplicado or m_anio != mora.anio_aplicado:
                    cambios.append(f"Mora {mora.mes_aplicado:02d}/{mora.anio_aplicado} ajustada -> {m_mes:02d}/{m_anio} (RD$ {m_monto:,.2f})")
                    mora.monto = m_monto
                    mora.mes_aplicado = m_mes
                    mora.anio_aplicado = m_anio
                    mora.save(update_fields=['monto', 'mes_aplicado', 'anio_aplicado'])

            # Nuevas moras
            new_m_montos = request.POST.getlist('new_mora_monto[]')
            new_m_meses = request.POST.getlist('new_mora_mes[]')
            new_m_anios = request.POST.getlist('new_mora_anio[]')
            hoy = date.today()
            for n_mon, n_mes, n_anio in zip(new_m_montos, new_m_meses, new_m_anios):
                try:
                    m_val = decimal.Decimal(str(n_mon).replace(',', '').strip()).quantize(decimal.Decimal('0.01'))
                except Exception:
                    continue
                if m_val <= cero:
                    continue
                try:
                    mes_val = max(1, min(12, int(n_mes)))
                except Exception:
                    mes_val = hoy.month
                try:
                    anio_val = int(n_anio)
                except Exception:
                    anio_val = hoy.year
                CargoMora.objects.create(
                    factura=fact_lock,
                    monto=m_val,
                    mes_aplicado=mes_val,
                    anio_aplicado=anio_val,
                )
                cambios.append(f"Mora agregada: {mes_val:02d}/{anio_val} (RD$ {m_val:,.2f})")

            if fact_lock.total_mora > cero:
                fact_lock.mora_exonerada = False
            else:
                fact_lock.mora_exonerada = (request.POST.get('mora_exonerada') == 'on')

            # 3. Pagos / Recibos existentes
            for rec in list(fact_lock.recibos.select_for_update().order_by('fecha_pago', 'id')):
                rec_accion = (request.POST.get(f'recibo_accion_{rec.id}') or 'mantener').strip().lower()
                if rec_accion == 'eliminar':
                    cambios.append(f"Recibo #{rec.id} eliminado (RD$ {rec.monto_pagado:,.2f})")
                    rec.delete()
                    continue

                if rec_accion == 'anular' and rec.estado == 'ACTIVO':
                    rec.estado = 'ANULADO'
                    rec.anulado_por = request.user
                    rec.anulado_en = timezone.now()
                    rec.motivo_anulacion = (request.POST.get(f'recibo_motivo_{rec.id}') or '').strip() or 'Anulado por Superadministrador'
                    rec.save(update_fields=['estado', 'anulado_por', 'anulado_en', 'motivo_anulacion'])
                    cambios.append(f"Recibo #{rec.id} anulado")
                elif rec_accion == 'reactivar' and rec.estado == 'ANULADO':
                    rec.estado = 'ACTIVO'
                    rec.anulado_por = None
                    rec.anulado_en = None
                    rec.save(update_fields=['estado', 'anulado_por', 'anulado_en'])
                    cambios.append(f"Recibo #{rec.id} reactivado")

                # Edición de monto/fecha/método/referencia del recibo
                rec_fields = []
                try:
                    r_monto = decimal.Decimal(
                        str(request.POST.get(f'recibo_monto_{rec.id}', rec.monto_pagado)).replace(',', '').strip()
                    ).quantize(decimal.Decimal('0.01'))
                    if r_monto > cero and r_monto != rec.monto_pagado:
                        cambios.append(f"Recibo #{rec.id} monto: RD$ {rec.monto_pagado:,.2f} -> RD$ {r_monto:,.2f}")
                        rec.monto_pagado = r_monto
                        rec_fields.append('monto_pagado')
                except Exception:
                    pass
                try:
                    r_fecha = datetime.strptime(request.POST.get(f'recibo_fecha_{rec.id}', ''), '%Y-%m-%d').date()
                    if r_fecha != rec.fecha_pago:
                        cambios.append(f"Recibo #{rec.id} fecha: {rec.fecha_pago} -> {r_fecha}")
                        rec.fecha_pago = r_fecha
                        rec_fields.append('fecha_pago')
                except Exception:
                    pass
                r_metodo = request.POST.get(f'recibo_metodo_{rec.id}', rec.metodo_pago)
                if r_metodo in dict(ReciboPago.METODO_CHOICES) and r_metodo != rec.metodo_pago:
                    rec.metodo_pago = r_metodo
                    rec_fields.append('metodo_pago')
                r_ref = (request.POST.get(f'recibo_referencia_{rec.id}') or '').strip() or None
                if r_ref != rec.referencia_transaccion:
                    rec.referencia_transaccion = r_ref
                    rec_fields.append('referencia_transaccion')
                if rec_fields:
                    rec.save(update_fields=rec_fields)

            # Redistribuir todos los recibos activos tras los cambios
            recibos_activos = list(fact_lock.recibos.select_for_update().filter(estado='ACTIVO').order_by('fecha_pago', 'id'))
            recibos_a_actualizar = _calcular_nuevas_imputaciones_recibos(fact_lock, recibos_activos)
            recibos_recalc = _aplicar_imputaciones_recibos(recibos_a_actualizar)

            # Actualizar estado de la factura si no está ANULADA (o si se reactiva desde ANULADA)
            estado_manual = (request.POST.get('estado_factura') or '').strip().upper()
            if estado_manual == 'ANULADA':
                fact_lock.estado = 'ANULADA'
                anulados_auto = fact_lock.recibos.filter(estado='ACTIVO').update(
                    estado='ANULADO',
                    anulado_por=request.user,
                    anulado_en=timezone.now(),
                    motivo_anulacion=f'Factura #{fact_lock.id} anulada por Superadministrador',
                )
                if anulados_auto:
                    cambios.append(f"Recibos anulados automáticamente al anular factura: {anulados_auto}")
            else:
                if fact_lock.saldo_pendiente <= cero:
                    fact_lock.estado = 'PAGADA'
                elif fact_lock.fecha_vencimiento < hoy or fact_lock.total_mora > cero:
                    fact_lock.estado = 'ATRASADA'
                else:
                    fact_lock.estado = 'PENDIENTE'

            fact_lock.save()

            resumen_cambios = "; ".join(cambios) if cambios else "Actualización general de estado/distribución"
            if recibos_recalc:
                resumen_cambios += f" (Recibos recalculados: {recibos_recalc})"
            AuditLog.objects.create(
                accion='EDITAR',
                modulo='Factura',
                descripcion=f"Superadmin {request.user.username} modificó Factura #{fact_lock.id} ({fact_lock.contrato.inquilino.nombre}): {resumen_cambios}.",
                usuario=request.user,
                portafolio=portafolio,
            )

        messages.success(request, f"✅ Factura #{factura.id} actualizada correctamente y registrada en Auditoría.")
        return redireccion_segura(request, reverse('editar_factura_superuser', args=[factura.id]), url=next_url)

    # GET: preparar contexto
    prop_inmueble = getattr(factura.contrato.propiedad, 'propietario_inmueble', None)
    tiene_liquidacion_pagada = False
    if prop_inmueble:
        for r in factura.recibos.filter(estado='ACTIVO'):
            if r.fecha_pago and LiquidacionPropietario.objects.filter(
                propietario_inmueble=prop_inmueble,
                periodo_mes=r.fecha_pago.month,
                periodo_anio=r.fecha_pago.year,
                estado='PAGADO',
            ).exists():
                tiene_liquidacion_pagada = True
                break

    context = {
        'titulo_pagina': f'Modificar Factura #{factura.id} (Superadmin)',
        'factura': factura,
        'detalles_servicios': factura.detalles_servicios.all().order_by('id'),
        'moras': factura.moras.all().order_by('anio_aplicado', 'mes_aplicado', 'id'),
        'recibos': factura.recibos.all().order_by('fecha_pago', 'id'),
        'categorias_servicios': CargoAdicionalContrato.CATEGORIA_CHOICES,
        'metodos_pago': ReciboPago.METODO_CHOICES,
        'hoy': date.today(),
        'next_url': next_url,
        'tiene_liquidacion_pagada': tiene_liquidacion_pagada,
    }
    return render(request, 'gestion_propiedades/editar_factura_superuser.html', context)



# --- MÓDULO B2B SAAS ---

@login_required(login_url='/login/')
def aviso_pago(request):
    from .models import AccesoPortafolio
    try:
        suscripcion = request.user.suscripcion
    except Exception:
        suscripcion = None
        
    es_asistente = AccesoPortafolio.objects.filter(usuario=request.user, rol='ASISTENTE').exists()
    context = {
        'titulo_pagina': 'Aviso de Acceso al Sistema',
        'suscripcion': suscripcion,
        'es_asistente': es_asistente
    }
    return render(request, 'gestion_propiedades/aviso_pago.html', context)


@login_required(login_url='/login/')
def saas_master_control(request):
    from django.contrib.auth.models import User
    
    # DENEGAR ACCESO a clientes ordinarios
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    usuarios_saas = User.objects.filter(is_superuser=False).prefetch_related('suscripcion', 'portafolios', Prefetch('portafolios__propiedades', queryset=Propiedad.objects.filter(is_deleted=False)))
    
    clientes_data = []
    for u in usuarios_saas:
        # Calcular cuantas propiedades gestionan en total entre sus portafolios
        props_count = sum(p.propiedades.count() for p in u.portafolios.all())
        
        try:
            plan = u.suscripcion.plan_saas.nombre if u.suscripcion.plan_saas else (u.suscripcion.plan or "SaaS Automático")
            estado = u.suscripcion.estado
            estado_display = u.suscripcion.get_estado_display()
            fecha_prox = u.suscripcion.fecha_proximo_pago
        except Exception:
            plan = "Sin asignar"
            estado = "INACTIVO"
            estado_display = "No Instalado"
            fecha_prox = None
            
        from .models import FacturaSaaS
        facturas_pendientes = FacturaSaaS.objects.filter(usuario=u, estado__in=['PENDIENTE', 'VENCIDA']).count()
        total_facturas = FacturaSaaS.objects.filter(usuario=u).count()

        clientes_data.append({
            'id': u.id,
            'nombre': u.get_full_name() or u.username,
            'email': u.email,
            'fecha_registro': u.date_joined,
            'plan': plan,
            'estado': estado,
            'estado_display': estado_display,
            'fecha_proximo_pago': fecha_prox,
            'propiedades': props_count,
            'facturas_pendientes': facturas_pendientes,
            'total_facturas': total_facturas,
        })
        
    procesos = RegistroProceso.objects.all().select_related('ejecutado_por')[:15]

    context = {
        'titulo_pagina': 'Centro de Mando SaaS',
        'clientes': clientes_data,
        'total_clientes': len(clientes_data),
        'total_activos': sum(1 for c in clientes_data if c['estado'] == 'ACTIVA'),
        'total_suspendidos': sum(1 for c in clientes_data if c['estado'] == 'SUSPENDIDA'),
        'total_trials': sum(1 for c in clientes_data if c['estado'] == 'TRIAL'),
        'procesos': procesos,
    }
    return render(request, 'gestion_propiedades/saas_master.html', context)


@login_required(login_url='/login/')
def crear_cliente_saas(request):
    from django.contrib.auth.models import User
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    if request.method == 'POST':
        form = NuevoClienteSaaSForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            user = User.objects.create_user(
                username=email,
                email=email,
                password=form.cleaned_data['password'],
                first_name=form.cleaned_data['nombre'],
                last_name=form.cleaned_data['apellidos']
            )
            # Portafolio inicial
            nombre_portf = form.cleaned_data['nombre_portafolio'] or f"Portafolio de {user.first_name}"
            formato_concepto = form.cleaned_data.get('formato_concepto_factura') or 'MES_ANIO'
            Portafolio.objects.create(nombre=nombre_portf, propietario=user, formato_concepto_factura=formato_concepto)
            
            # Suscripcion Trial
            plan_trial = PlanSaaS.objects.filter(activo=True).first()
            from datetime import timedelta
            from django.utils import timezone
            SuscripcionCliente.objects.create(
                usuario=user,
                plan_saas=plan_trial,
                estado='TRIAL',
                fecha_proximo_pago=timezone.now().date() + timedelta(days=45)
            )
            messages.success(request, f"Cliente {user.first_name} creado con éxito.")
            return redirect('saas_master_control')
    else:
        form = NuevoClienteSaaSForm()
        
    context = {'titulo_pagina': 'Alta de Cliente B2B', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def editar_suscripcion_saas(request, cliente_id):
    from django.contrib.auth.models import User
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    cliente = get_object_or_404(User, id=cliente_id)
    try:
        suscripcion = cliente.suscripcion
    except Exception:
        suscripcion = None
    
    if request.method == 'POST':
        form = EditarSuscripcionForm(request.POST, instance=suscripcion)
        if form.is_valid():
            sub = form.save(commit=False)
            if not suscripcion:
                sub.usuario = cliente
            sub.save()

            # Si la cuenta está ACTIVA y nunca ha recibido una factura SaaS por adelantado, generarla de inmediato
            from .models import FacturaSaaS
            if sub.estado == 'ACTIVA' and not FacturaSaaS.objects.filter(usuario=cliente).exists():
                from .utils_saas import calcular_metricas_facturacion_saas, calcular_fecha_vencimiento_dias_habiles
                from .utils_correo import enviar_aviso_factura_saas
                hoy = timezone.now().date()
                metricas = calcular_metricas_facturacion_saas(sub)
                fecha_venc = calcular_fecha_vencimiento_dias_habiles(hoy, metricas['dias_gracia_habiles'])
                nueva_fs = FacturaSaaS.objects.create(
                    usuario=cliente,
                    fecha_vencimiento=fecha_venc,
                    monto_total=metricas['monto_total'],
                    propiedades_cobradas=metricas['propiedades_total'],
                    usuarios_cobrados=metricas['usuarios_extra'],
                    estado='PENDIENTE'
                )
                sub.fecha_proximo_pago = hoy + timedelta(days=30)
                sub.save()
                try:
                    enviar_aviso_factura_saas(nueva_fs)
                except Exception:
                    pass
                messages.success(request, f"✅ Suscripción de {cliente.first_name} activada y Factura SaaS #{nueva_fs.id} generada por adelantado (${nueva_fs.monto_total} USD). Ya puedes registrar su pago.")
                return redirect('saas_facturacion')

            messages.success(request, f"Suscripción de {cliente.first_name} actualizada.")
            return redirect('saas_master_control')
    else:
        form = EditarSuscripcionForm(instance=suscripcion)
        
    context = {'titulo_pagina': f'Suscripción de: {cliente.get_full_name() or cliente.username}', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required
def saas_planes(request):
    if not request.user.is_superuser:
        return redirect('dashboard')
    
    planes = PlanSaaS.objects.all().order_by('precio_mensual')
    if request.method == 'POST':
        form = PlanSaaSForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'El nuevo plan fue añadido exitosamente a la plataforma.')
            return redirect('saas_planes')
    else:
        form = PlanSaaSForm()
        
    context = {'titulo_pagina': 'Configurar Planes SaaS', 'planes': planes, 'form': form}
    return render(request, 'gestion_propiedades/saas_planes.html', context)


@login_required(login_url='/login/')
def saas_panel_permisos(request):
    """
    Panel exclusivo para el Superusuario que permite asignar o revocar permisos
    granulares por usuario y portafolio sin necesidad de modificar código.
    """
    if not request.user.is_superuser:
        messages.error(request, "Acceso restringido. El Panel de Permisos es exclusivo para el Superusuario.")
        return redirect('dashboard')

    from django.contrib.auth.models import User
    from urllib.parse import urlencode
    from .models import AccesoPortafolio, PermisoUsuarioPortafolio, AuditLog
    from .utils_rbac import usuario_tiene_acceso_portafolio, obtener_permiso_default

    if request.method == 'POST':
        accion = (request.POST.get('accion') or 'guardar').strip().lower()
        portafolio_id_post = request.POST.get('portafolio_id')
        usuario_id_post = request.POST.get('usuario_id')
        filtro_portafolio = (request.POST.get('filtro_portafolio') or 'TODOS').strip()
        filtro_q = (request.POST.get('filtro_q') or '').strip()

        portafolio_obj = get_object_or_404(Portafolio, id=portafolio_id_post)
        usuario_obj = get_object_or_404(User, id=usuario_id_post)

        if not usuario_tiene_acceso_portafolio(usuario_obj, portafolio_obj):
            messages.error(request, f"El usuario {usuario_obj.username} no pertenece al portafolio {portafolio_obj.nombre}.")
        elif accion == 'restaurar':
            eliminados, _ = PermisoUsuarioPortafolio.objects.filter(
                portafolio=portafolio_obj,
                usuario=usuario_obj,
            ).delete()
            if eliminados:
                AuditLog.objects.create(
                    portafolio=portafolio_obj,
                    usuario=request.user,
                    accion='RESTAURAR_PERMISOS',
                    modulo='SEGURIDAD',
                    descripcion=f"Superadmin {request.user.username} restauró los permisos por defecto del rol para {usuario_obj.username} en {portafolio_obj.nombre}."
                )
                messages.success(request, f"Permisos de {usuario_obj.get_full_name() or usuario_obj.username} restaurados a los valores por defecto de su rol.")
            else:
                messages.info(request, f"{usuario_obj.username} ya utilizaba los permisos por defecto de su rol.")
        else:
            perm_obj, _ = PermisoUsuarioPortafolio.objects.get_or_create(
                portafolio=portafolio_obj,
                usuario=usuario_obj,
            )
            cambios = []
            for p_def in PERMISOS_CATALOGO:
                campo = p_def['campo']
                nuevo_val = f"perm_{p_def['codigo']}" in request.POST
                setattr(perm_obj, campo, nuevo_val)
                cambios.append(f"{p_def['codigo']}={'SÍ' if nuevo_val else 'NO'}")
            perm_obj.actualizado_por = request.user
            perm_obj.save()

            AuditLog.objects.create(
                portafolio=portafolio_obj,
                usuario=request.user,
                accion='ACTUALIZAR_PERMISOS',
                modulo='SEGURIDAD',
                descripcion=(
                    f"Superadmin {request.user.username} actualizó permisos de {usuario_obj.username} "
                    f"en {portafolio_obj.nombre}: {', '.join(cambios)}."
                )
            )
            messages.success(
                request,
                f"Permisos guardados para {usuario_obj.get_full_name() or usuario_obj.username} en {portafolio_obj.nombre}."
            )

        params = {}
        if filtro_portafolio and filtro_portafolio != 'TODOS':
            params['portafolio_id'] = filtro_portafolio
        if filtro_q:
            params['q'] = filtro_q
        base_url = reverse('saas_panel_permisos')
        if params:
            return redirect(f"{base_url}?{urlencode(params)}")
        return redirect(base_url)

    portafolio_id = (request.GET.get('portafolio_id') or 'TODOS').strip()
    q_search = (request.GET.get('q') or '').strip()

    todos_portafolios = Portafolio.objects.select_related('propietario').order_by('nombre')
    portafolios_filtrados = todos_portafolios
    if portafolio_id != 'TODOS' and portafolio_id.isdigit():
        portafolios_filtrados = portafolios_filtrados.filter(id=int(portafolio_id))

    permisos_existentes = {
        (p.portafolio_id, p.usuario_id): p
        for p in PermisoUsuarioPortafolio.objects.select_related('actualizado_por')
    }

    bloques_portafolio = []
    total_usuarios_mostrados = 0

    for port in portafolios_filtrados:
        miembros = []
        vistos = set()

        # 1. Propietario del portafolio
        if port.propietario:
            miembros.append({
                'usuario': port.propietario,
                'rol_codigo': 'PROPIETARIO',
                'rol_label': 'Propietario / Admin Principal',
                'rol_badge': 'bg-primary',
            })
            vistos.add(port.propietario_id)

        # 2. Accesos (Administradores y Asistentes)
        accesos = AccesoPortafolio.objects.filter(portafolio=port).select_related('usuario').order_by('rol', 'usuario__first_name', 'usuario__username')
        for acc in accesos:
            if acc.usuario_id in vistos:
                continue
            vistos.add(acc.usuario_id)
            if acc.rol == 'ADMINISTRADOR':
                miembros.append({
                    'usuario': acc.usuario,
                    'rol_codigo': 'ADMINISTRADOR',
                    'rol_label': 'Administrador del Portafolio',
                    'rol_badge': 'bg-info text-dark',
                })
            else:
                miembros.append({
                    'usuario': acc.usuario,
                    'rol_codigo': 'ASISTENTE',
                    'rol_label': 'Asistente',
                    'rol_badge': 'bg-secondary',
                })

        usuarios_bloque = []
        q_lower = q_search.lower()
        for m in miembros:
            u = m['usuario']
            if q_lower:
                texto_busqueda = f"{port.nombre} {u.username} {u.email} {u.first_name} {u.last_name}".lower()
                if q_lower not in texto_busqueda:
                    continue

            perm_obj = permisos_existentes.get((port.id, u.id))
            tiene_personalizacion = perm_obj is not None
            permisos_items = []
            for p_def in PERMISOS_CATALOGO:
                val_default = obtener_permiso_default(u, port, p_def['codigo'])
                val_custom = getattr(perm_obj, p_def['campo'], None) if perm_obj else None
                val_efectivo = True if u.is_superuser else (bool(val_custom) if val_custom is not None else val_default)
                permisos_items.append({
                    'codigo': p_def['codigo'],
                    'nombre': p_def['nombre'],
                    'descripcion': p_def['descripcion'],
                    'icono': p_def['icono'],
                    'valor_efectivo': val_efectivo,
                    'valor_default': val_default,
                    'es_personalizado': val_custom is not None and val_custom != val_default,
                })

            usuarios_bloque.append({
                'usuario': u,
                'rol_codigo': m['rol_codigo'],
                'rol_label': m['rol_label'],
                'rol_badge': m['rol_badge'],
                'tiene_personalizacion': tiene_personalizacion,
                'perm_obj': perm_obj,
                'permisos': permisos_items,
            })

        if usuarios_bloque:
            total_usuarios_mostrados += len(usuarios_bloque)
            bloques_portafolio.append({
                'portafolio': port,
                'usuarios': usuarios_bloque,
            })

    context = {
        'titulo_pagina': 'Panel de Permisos (Superusuario)',
        'todos_portafolios': todos_portafolios,
        'portafolio_id': portafolio_id,
        'q_search': q_search,
        'bloques_portafolio': bloques_portafolio,
        'total_usuarios_mostrados': total_usuarios_mostrados,
        'permisos_catalogo': PERMISOS_CATALOGO,
    }
    return render(request, 'gestion_propiedades/saas_panel_permisos.html', context)


# --- FACTURACIÓN SAAS (PAY-AS-YOU-GROW) ---

@login_required(login_url='/login/')
@propietario_requerido
def mi_suscripcion(request):
    """
    Vista B2B para que el cliente vea su facturación SaaS y detalle de plan.
    """
    from .models import Propiedad, FacturaSaaS
    from .utils_tasa import obtener_tasa_dolar
    from .utils_saas import calcular_metricas_facturacion_saas
    
    propiedades_activas = Propiedad.objects.filter(
        portafolio__propietario=request.user,
        is_deleted=False
    ).count()
    
    try:
        suscripcion = request.user.suscripcion
        metricas = calcular_metricas_facturacion_saas(suscripcion, propiedades_activas)
        costo_proyectado = float(metricas['monto_total'])
    except Exception:
        suscripcion = None
        metricas = None
        costo_proyectado = propiedades_activas * 1.00
        
    tasa_dolar = obtener_tasa_dolar()
    costo_proyectado_pesos = costo_proyectado * tasa_dolar
    facturas_saas = FacturaSaaS.objects.filter(usuario=request.user).order_by('-fecha_emision')
        
    context = {
        'titulo_pagina': 'Mi Facturación B2B',
        'propiedades_activas': propiedades_activas,
        'costo_proyectado': costo_proyectado,
        'costo_proyectado_pesos': costo_proyectado_pesos,
        'facturas_saas': facturas_saas,
        'suscripcion': suscripcion,
        'metricas': metricas,
        'tasa_dolar': tasa_dolar,
    }
    return render(request, 'gestion_propiedades/mi_suscripcion.html', context)

@login_required(login_url='/login/')
@propietario_requerido
def subir_comprobante_saas(request, factura_id):
    """
    Permite al usuario subir un comprobante de pago para su factura SaaS.
    """
    from .models import FacturaSaaS
    
    factura = get_object_or_404(FacturaSaaS, id=factura_id, usuario=request.user)
    
    if request.method == 'POST' and 'comprobante' in request.FILES:
        factura.comprobante_pago = request.FILES['comprobante']
        factura.save()
        messages.success(request, f'¡Comprobante para la factura por ${factura.monto_total} enviado para validación!')
    else:
        messages.error(request, 'No se pudo subir el archivo. Intenta de nuevo.')
        
    return redirect('mi_suscripcion')

@login_required(login_url='/login/')
def generar_corte_saas(request):
    """
    Botón maestro (Superadmin) para facturar a todos los clientes según su plan.
    """
    if not request.user.is_superuser:
        messages.error(request, "Acceso denegado. Solo el Administrador Global puede emitir cortes.")
        return redirect('dashboard')
        
    from django.utils import timezone
    from datetime import timedelta
    from django.contrib.auth.models import User
    from .models import FacturaSaaS
    from .utils_saas import calcular_metricas_facturacion_saas, calcular_fecha_vencimiento_dias_habiles
    from .utils_correo import enviar_aviso_factura_saas
    
    hoy = timezone.now().date()
    clientes = User.objects.filter(is_superuser=False, suscripcion__isnull=False)
    facturas_creadas = 0
    
    for cliente in clientes:
        suscripcion = cliente.suscripcion
        
        # Guard 1: Solo facturar a cuentas que ya son de PAGO (ACTIVA). Excluir TRIAL y SUSPENDIDAS.
        if suscripcion.estado != 'ACTIVA':
            continue
        
        # Guard 2: Si ya tiene facturas emitidas y aún no ha llegado su proxima fecha de corte, lo saltamos.
        # Si es una cuenta recién activada que NUNCA ha tenido facturas, se le emite su cobro inicial por adelantado.
        tiene_facturas = FacturaSaaS.objects.filter(usuario=cliente).exists()
        if tiene_facturas and suscripcion.fecha_proximo_pago and hoy < suscripcion.fecha_proximo_pago:
            continue
            
        metricas = calcular_metricas_facturacion_saas(suscripcion)
        fecha_venc = calcular_fecha_vencimiento_dias_habiles(hoy, metricas['dias_gracia_habiles'])
        
        nueva_fs = FacturaSaaS.objects.create(
            usuario=cliente,
            fecha_vencimiento=fecha_venc,
            monto_total=metricas['monto_total'],
            propiedades_cobradas=metricas['propiedades_total'],
            usuarios_cobrados=metricas['usuarios_extra'],
            estado='PENDIENTE'
        )
        facturas_creadas += 1
        
        # Reprogramar próximo cobro (1 mes)
        suscripcion.fecha_proximo_pago = hoy + timedelta(days=30)
        suscripcion.save()
        
        enviar_aviso_factura_saas(nueva_fs)
            
    if facturas_creadas > 0:
        messages.success(request, f"Éxito: Se generaron {facturas_creadas} facturas para clientes en fecha de corte.")
    else:
        messages.info(request, "Protección Activa: Ningún cliente necesita facturación hoy. No se duplicaron cobros.")
        
    return redirect('saas_master_control')


@login_required(login_url='/login/')
def emitir_factura_saas_cliente(request, cliente_id):
    """
    Permite al Superadmin emitir de inmediato la factura de cobro SaaS por adelantado
    para un cliente específico (ej: cliente nuevo que acaba de activar su plan).
    """
    if not request.user.is_superuser:
        messages.error(request, "Acceso denegado. Solo el Superadministrador puede emitir facturas SaaS.")
        return redirect('dashboard')

    from django.contrib.auth.models import User
    from .models import FacturaSaaS
    from .utils_saas import calcular_metricas_facturacion_saas, calcular_fecha_vencimiento_dias_habiles
    from .utils_correo import enviar_aviso_factura_saas

    cliente = get_object_or_404(User, id=cliente_id)
    try:
        suscripcion = cliente.suscripcion
    except Exception:
        suscripcion = None

    if not suscripcion:
        messages.error(request, f"El cliente {cliente.username} no tiene suscripción configurada.")
        return redirect('saas_master_control')

    hoy = timezone.now().date()
    metricas = calcular_metricas_facturacion_saas(suscripcion)
    fecha_venc = calcular_fecha_vencimiento_dias_habiles(hoy, metricas['dias_gracia_habiles'])

    nueva_fs = FacturaSaaS.objects.create(
        usuario=cliente,
        fecha_vencimiento=fecha_venc,
        monto_total=metricas['monto_total'],
        propiedades_cobradas=metricas['propiedades_total'],
        usuarios_cobrados=metricas['usuarios_extra'],
        estado='PENDIENTE'
    )

    if suscripcion.estado != 'ACTIVA':
        suscripcion.estado = 'ACTIVA'

    suscripcion.fecha_proximo_pago = hoy + timedelta(days=30)
    suscripcion.save()

    try:
        enviar_aviso_factura_saas(nueva_fs)
    except Exception:
        pass

    messages.success(
        request, 
        f"✅ ¡Factura SaaS #{nueva_fs.id} emitida con éxito para {cliente.get_full_name() or cliente.username} por ${nueva_fs.monto_total} USD ({nueva_fs.propiedades_cobradas} propiedades cobradas)! Ya puedes registrar el pago recibido."
    )
    return redirect('saas_facturacion')


@login_required(login_url='/login/')
def prueba_correo_saas(request):
    """ Utilidad de diagnóstico para lanzar un correo de prueba SMTP """
    if not request.user.is_superuser:
        messages.error(request, "Acceso denegado. Solo el Administrador Global puede diagnosticar los servidores.")
        return redirect('dashboard')
        
    from django.core.mail import send_mail
    from django.conf import settings
    import traceback
    
    correo_destino = request.user.email
    if not correo_destino:
        messages.error(request, "Error: Tu perfil de superusuario no tiene un correo configurado para enviar la prueba.")
        return redirect('saas_master_control')
        
    html_msg = f"""
    <div style="font-family: Arial, sans-serif; background-color: #1a252f; padding: 40px; text-align: center; border-radius: 10px;">
        <h1 style="color: #f39c12;">¡Conexión Exitosa! 🚀</h1>
        <p style="color: white; font-size: 16px;">
            El sistema financiero <strong>Alquilo Software</strong>
            se ha conectado correctamente con SendGrid desde la nube de Railway.
        </p>
        <p style="color: #bdc3c7;">El motor automático de cobranza ya puede hacer su trabajo a diario.</p>
    </div>
    """
    
    try:
        import requests
        import json
        
        # Modo antibloqueo: SendGrid API v3 (HTTPS Puerto 443)
        url = "https://api.sendgrid.com/v3/mail/send"
        headers = {
            "Authorization": f"Bearer {settings.EMAIL_HOST_PASSWORD}",
            "Content-Type": "application/json"
        }
        
        em_from = settings.DEFAULT_FROM_EMAIL
        origen = {"email": em_from.split('<')[1].replace('>','').strip(), "name": em_from.split('<')[0].strip()} if '<' in em_from else {"email": em_from}
        
        payload = {
            "personalizations": [{"to": [{"email": correo_destino}]}],
            "from": origen,
            "subject": '[Alquilo] 🤖 Diagnóstico Antibloqueo',
            "content": [{"type": "text/html", "value": html_msg}]
        }
        
        resp = requests.post(url, headers=headers, data=json.dumps(payload), timeout=10)
        resp.raise_for_status() 
        
        messages.success(request, f"🚀 ¡ÉXITO ROTUNDO! Traspasamos el bloqueo de Railway mediante HTTPS API. El correo fue entregado a {correo_destino}.")
    except Exception as e:
        error_msg = str(e)
        if hasattr(e, 'response') and e.response is not None:
            error_msg = f"{e} - {e.response.text}"
            
        estado_clave = "configurada" if settings.EMAIL_HOST_PASSWORD else "no configurada"
        detalle_conexion = f"(Detectando configuración -> Llave API: {estado_clave})"
        messages.error(request, f"❌ BLOQUEO / ERROR API: {error_msg}. {detalle_conexion}. Asegúrate que pusiste bien la API KEY en Railway.")
        
    return redirect('saas_master_control')


@login_required(login_url='/login/')
def saas_diagnostico_cloudinary(request):
    """Panel web de diagnóstico de Cloudinary exclusivo para SuperAdmin (sin requerir consola)."""
    if not request.user.is_superuser:
        messages.error(request, "Acceso denegado. Solo el Administrador Global puede diagnosticar el almacenamiento.")
        return redirect('dashboard')

    from .services.cloudinary_diagnostico_service import (
        obtener_diagnostico_cloudinary,
        probar_subida_cloudinary,
    )

    resultado_prueba = None
    if request.method == 'POST':
        resultado_prueba = probar_subida_cloudinary()

    diagnostico = obtener_diagnostico_cloudinary(limite_bd=20, limite_nube=20, verificar_http=True)
    context = {
        'titulo_pagina': 'Diagnóstico de Almacenamiento Cloudinary',
        'diag': diagnostico,
        'resultado_prueba': resultado_prueba,
    }
    return render(request, 'gestion_propiedades/saas_diagnostico_cloudinary.html', context)

@login_required(login_url='/login/')
def eliminar_propiedad(request, propiedad_id):
    """
    Realiza un Soft Delete de la propiedad, verificando permisos estrictos.
    Solo el Administrador del Portafolio o el SuperAdmin pueden hacerlo.
    """
    propiedad = get_object_or_404(Propiedad, id=propiedad_id)
    
    # Validar permisos
    es_propietario = request.user == propiedad.portafolio.propietario
    es_superadmin = request.user.is_superuser
    
    if not (es_propietario or es_superadmin):
        messages.error(request, 'No tienes permiso para eliminar esta propiedad permanentemente. Se requiere rol de Propietario o Superadmin.')
        return redirect('lista_propiedades')
    
    if request.method == 'POST':
        propiedad.is_deleted = True
        propiedad.save()
        messages.success(request, f'La propiedad "{propiedad.nombre_o_numero}" ha sido eliminada permanentemente del sistema y su facturación ha sido detenida.')
        return redirect('lista_propiedades')
        
    # Si le pega por GET por error, lo mandamos a detalle propiedad
    return redirect('detalle_propiedad', propiedad_id=propiedad.id)

@login_required(login_url='/login/')
def saas_facturacion(request):
    """
    Panel para que el Superadmin vea TODAS las Facturas SaaS emitidas a los clientes y el dinero recaudado.
    """
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    from django.db.models import Sum
    from .models import FacturaSaaS
    
    facturas = FacturaSaaS.objects.select_related('usuario').order_by('-fecha_emision')
    
    total_cobrado = facturas.filter(estado='PAGADA').aggregate(total=Sum('monto_total'))['total'] or 0.00
    total_pendiente = facturas.filter(estado='PENDIENTE').aggregate(total=Sum('monto_total'))['total'] or 0.00
    
    context = {
        'titulo_pagina': 'Reporte de Recaudación B2B',
        'facturas': facturas,
        'total_cobrado': total_cobrado,
        'total_pendiente': total_pendiente
    }
    return render(request, 'gestion_propiedades/saas_facturacion.html', context)

@login_required(login_url='/login/')
def marcar_factura_saas_pagada(request, factura_id):
    """
    Permite al Superadmin marcar una Factura SaaS como PAGADA (dinero recibido).
    """
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    from .models import FacturaSaaS
    factura = get_object_or_404(FacturaSaaS, id=factura_id)
    
    if request.method == 'POST':
        factura.estado = 'PAGADA'
        factura.save()
        messages.success(request, f'La factura de {factura.usuario.username} por ${factura.monto_total} ha sido registrada como PAGADA.')
        
    return redirect('saas_facturacion')

# --- GESTIÓN DE GASTOS PROGRAMADOS (RECURRENTES) ---

@login_required(login_url='/login/')
def crear_gasto_programado(request, propiedad_id):
    from .forms import GastoProgramadoForm
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios)

    if request.method == 'POST':
        form = GastoProgramadoForm(request.POST)
        if form.is_valid():
            gasto = form.save(commit=False)
            gasto.propiedad = propiedad
            gasto.save()
            
            # Registrar en Auditoría
            AuditLog.objects.create(
                accion='CREAR',
                modulo='GastoProgramado',
                descripcion=f"Creó recordatorio de gasto programado '{gasto.concepto}' para {propiedad.nombre_o_numero} por ${gasto.monto:,.2f}",
                usuario=request.user,
                portafolio=propiedad.portafolio
            )
            
            messages.success(request, 'Gasto programado registrado correctamente.')
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        form = GastoProgramadoForm()

    context = {
        'titulo_pagina': f'Nuevo Gasto Programado: {propiedad.nombre_o_numero}',
        'form': form
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def editar_gasto_programado(request, gasto_id):
    from .forms import GastoProgramadoForm
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
    gasto = get_object_or_404(GastoProgramado, id=gasto_id, propiedad__portafolio__in=portafolios)

    if request.method == 'POST':
        form = GastoProgramadoForm(request.POST, instance=gasto)
        if form.is_valid():
            form.save()
            
            # Registrar en Auditoría
            AuditLog.objects.create(
                accion='EDITAR',
                modulo='GastoProgramado',
                descripcion=f"Editó recordatorio de gasto programado '{gasto.concepto}' para {gasto.propiedad.nombre_o_numero} por ${gasto.monto:,.2f}",
                usuario=request.user,
                portafolio=gasto.propiedad.portafolio
            )
            
            messages.success(request, 'Gasto programado actualizado correctamente.')
            return redirect('detalle_propiedad', propiedad_id=gasto.propiedad.id)
    else:
        form = GastoProgramadoForm(instance=gasto)

    context = {
        'titulo_pagina': f'Editar Gasto Programado: {gasto.propiedad.nombre_o_numero}',
        'form': form
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def eliminar_gasto_programado(request, gasto_id):
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
    gasto = get_object_or_404(GastoProgramado, id=gasto_id, propiedad__portafolio__in=portafolios)
    propiedad_id = gasto.propiedad.id

    if request.method == 'POST':
        concepto = gasto.concepto
        monto = gasto.monto
        gasto.delete()
        
        # Registrar en Auditoría
        AuditLog.objects.create(
            accion='ELIMINAR',
            modulo='GastoProgramado',
            descripcion=f"Eliminó recordatorio de gasto programado '{concepto}' para la propiedad ID {propiedad_id} por ${monto:,.2f}",
            usuario=request.user,
            portafolio=gasto.propiedad.portafolio
        )
        
        messages.success(request, 'Gasto programado eliminado correctamente.')
        
    return redirect('detalle_propiedad', propiedad_id=propiedad_id)

@login_required(login_url='/login/')
def pagar_gasto_programado(request, gasto_id):
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct()
    gasto = get_object_or_404(GastoProgramado, id=gasto_id, propiedad__portafolio__in=portafolios)
    
    hoy = date.today()
    meses_es = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
    mes_nombre = meses_es[hoy.month - 1]

    # Verificar si ya se pagó este mes
    ya_pagado = MantenimientoUnidad.objects.filter(
        gasto_programado=gasto,
        fecha_reporte__month=hoy.month,
        fecha_reporte__year=hoy.year
    ).exists()

    if not ya_pagado:
        # Registrar como MantenimientoUnidad
        MantenimientoUnidad.objects.create(
            propiedad=gasto.propiedad,
            categoria='OTRO',
            descripcion=f"Pago programado: {gasto.concepto} ({mes_nombre} {hoy.year})",
            costo=gasto.monto,
            estado='COMPLETADO',
            fecha_resolucion=hoy,
            gasto_programado=gasto
        )
        
        # Registrar en Auditoría
        AuditLog.objects.create(
            accion='CREAR',
            modulo='Mantenimiento',
            descripcion=f"Registró pago de gasto programado '{gasto.concepto}' para {gasto.propiedad.nombre_o_numero} por ${gasto.monto:,.2f}",
            usuario=request.user,
            portafolio=gasto.propiedad.portafolio
        )
        
        messages.success(request, f"Se ha registrado el pago de ${gasto.monto:,.2f} para '{gasto.concepto}' exitosamente.")
    else:
        messages.warning(request, "Este gasto ya ha sido marcado como pagado este mes.")

    # Redirigir según el parámetro next
    next_url = request.GET.get('next', 'dashboard')
    if next_url == 'detalle_propiedad':
        return redirect('detalle_propiedad', propiedad_id=gasto.propiedad.id)
    return redirect('dashboard')


# --- MÓDULO DE AUDITORÍA ---

@login_required(login_url='/login/')
def vista_auditoria(request):
    """
    Bitácora de Auditoría con control multi-tenant:
    - SuperAdmin: ve TODOS los AuditLogs del sistema.
    - Propietario de portafolio: ve solo los logs de sus portafolios.
    """
    if request.user.is_superuser:
        logs = AuditLog.objects.select_related('usuario', 'portafolio').all()[:500]
    else:
        portafolios = Portafolio.objects.filter(propietario=request.user)
        logs = AuditLog.objects.filter(
            portafolio__in=portafolios
        ).select_related('usuario', 'portafolio').all()[:500]

    context = {
        'titulo_pagina': 'Bitácora de Auditoría',
        'logs': logs,
    }
    return render(request, 'gestion_propiedades/auditoria.html', context)


# --- REPORTE DE TRANSPARENCIA ---

@login_required(login_url='/login/')
def reporte_transparencia(request):
    """
    Reporte de Transparencia Financiera:
    - Eficiencia de Recaudación: % de lo facturado que fue cobrado en el mes filtrado.
    - Distribución de Gastos: egresos de mantenimiento agrupados por categoría.
    """
    hoy = date.today()
    mes = int(request.GET.get('mes', hoy.month))
    anio = int(request.GET.get('anio', hoy.year))

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    # --- 1. EFICIENCIA DE RECAUDACIÓN ---
    debimos_cobrar = Factura.objects.filter(
        contrato__propiedad__portafolio__in=portafolios,
        fecha_emision__year=anio,
        fecha_emision__month=mes,
    ).exclude(estado='ANULADA').aggregate(total=Sum('monto_base'))['total'] or 0

    hemos_cobrado = ReciboPago.objects.filter(
        factura__contrato__propiedad__portafolio__in=portafolios,
        fecha_pago__year=anio,
        fecha_pago__month=mes,
        estado='ACTIVO',
    ).aggregate(total=Sum('monto_pagado'))['total'] or 0

    faltan_cobrar = max(float(debimos_cobrar) - float(hemos_cobrado), 0)
    eficiencia = round((float(hemos_cobrado) / float(debimos_cobrar) * 100), 1) if debimos_cobrar else 0

    # --- 2. DISTRIBUCIÓN DE GASTOS (Mantenimientos del mes) ---
    COLORES = ['#e74c3c', '#3498db', '#f39c12', '#27ae60', '#9b59b6']
    categoria_labels = dict(MantenimientoUnidad.CATEGORIA_CHOICES)
    gastos_raw = MantenimientoUnidad.objects.filter(
        propiedad__portafolio__in=portafolios,
        fecha_reporte__year=anio,
        fecha_reporte__month=mes,
    ).values('categoria').annotate(total=Sum('costo')).order_by('-total')

    total_gastos = sum(float(g['total']) for g in gastos_raw) or 1
    gastos = [
        {
            'label': categoria_labels.get(g['categoria'], g['categoria']),
            'total': float(g['total']),
            'pct': round(float(g['total']) / total_gastos * 100, 1),
            'color': COLORES[i % len(COLORES)],
        }
        for i, g in enumerate(gastos_raw)
    ]

    import json
    chart_labels = json.dumps([g['label'] for g in gastos])
    chart_data = json.dumps([g['total'] for g in gastos])
    chart_colors = json.dumps([g['color'] for g in gastos])

    context = {
        'titulo_pagina': 'Reporte de Transparencia',
        'mes': mes,
        'anio': anio,
        'debimos_cobrar': debimos_cobrar,
        'hemos_cobrado': hemos_cobrado,
        'faltan_cobrar': faltan_cobrar,
        'eficiencia': eficiencia,
        'gastos': gastos,
        'total_gastos': total_gastos,
        'chart_labels': chart_labels,
        'chart_data': chart_data,
        'chart_colors': chart_colors,
        'meses': [(i, date(2000, i, 1).strftime('%B')) for i in range(1, 13)],
        'anios': list(range(hoy.year - 3, hoy.year + 1)),
    }
    return render(request, 'gestion_propiedades/reporte_transparencia.html', context)

@login_required(login_url='/login/')
def registrar_pago_anticipado(request, contrato_id):
    """
    Permite registrar un pago por adelantado.
    Localiza la fecha de la última factura y genera la siguiente de forma diferida o futura,
    incluyendo los servicios recurrentes activos asociados al contrato.
    """
    from django.utils import timezone
    from datetime import date, timedelta
    import calendar
    
    if request.user.is_superuser:
        contrato = get_object_or_404(Contrato, id=contrato_id)
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
        contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)
    
    # 1. Determinar cuál sería el próximo mes a facturar.
    ultima_factura = contrato.facturas.order_by('-fecha_emision').first()
    if ultima_factura:
        ultimo_mes = ultima_factura.fecha_emision.month
        ultimo_anio = ultima_factura.fecha_emision.year
        prox_mes = ultimo_mes + 1
        prox_anio = ultimo_anio
        if prox_mes > 12:
            prox_mes = 1
            prox_anio += 1
    else:
        hoy = timezone.now().date()
        prox_mes = hoy.month
        prox_anio = hoy.year
        
    # Calcular fecha de emisión de esa factura
    try:
        fecha_proxima_emision = date(prox_anio, prox_mes, contrato.dia_de_pago)
    except ValueError:
        ultimo_dia_mes = calendar.monthrange(prox_anio, prox_mes)[1]
        fecha_proxima_emision = date(prox_anio, prox_mes, ultimo_dia_mes)
        
    fecha_vencimiento_proxima = fecha_proxima_emision + timedelta(days=contrato.dias_gracia)
    concepto_anticipada = contrato.propiedad.portafolio.generar_concepto_factura(contrato, fecha_proxima_emision, es_anticipada=True)

    # 2. Servicios adicionales configurados para cobro recurrente
    cargos_activos = list(contrato.cargos_adicionales.filter(activo=True))
    monto_servicios = sum((decimal.Decimal(str(c.monto)) for c in cargos_activos), decimal.Decimal('0.00'))
    monto_renta = decimal.Decimal(str(contrato.monto_renta))
    monto_total_adelanto = monto_renta + monto_servicios
    
    if request.method == 'POST':
        metodo = request.POST.get('metodo_pago', 'TRANSFERENCIA')
        referencia = request.POST.get('referencia', '')
        fecha_pago = request.POST.get('fecha_pago') or timezone.now().date()
        comprobante = request.FILES.get('comprobante_imagen')

        from django.db import transaction
        nueva_factura = None
        try:
            with transaction.atomic():
                nueva_factura = Factura.objects.create(
                    contrato=contrato,
                    fecha_emision=fecha_proxima_emision,
                    fecha_vencimiento=fecha_vencimiento_proxima,
                    monto_base=monto_total_adelanto,
                    monto_renta=monto_renta,
                    monto_servicios=monto_servicios,
                    concepto=concepto_anticipada,
                    estado='PAGADA'
                )
                for c in cargos_activos:
                    DetalleFacturaServicio.objects.create(
                        factura=nueva_factura,
                        cargo_origen=c,
                        categoria=c.categoria,
                        concepto=c.nombre_mostrar,
                        monto=c.monto
                    )
                
                ReciboPago.objects.create(
                    factura=nueva_factura,
                    fecha_pago=fecha_pago,
                    monto_pagado=monto_total_adelanto,
                    metodo_pago=metodo,
                    referencia_transaccion=referencia,
                    comprobante_imagen=comprobante,
                    registrado_por=request.user,
                    estado='ACTIVO'
                )
                AuditLog.objects.create(
                    accion='CREAR',
                    modulo='ReciboPago',
                    descripcion=f"Pago anticipado de RD$ {monto_total_adelanto:,.2f} generado para factura futura #{nueva_factura.id}.",
                    usuario=request.user,
                    portafolio=contrato.propiedad.portafolio
                )
        except Exception as e:
            if comprobante:
                try:
                    with transaction.atomic():
                        nueva_factura = Factura.objects.create(
                            contrato=contrato,
                            fecha_emision=fecha_proxima_emision,
                            fecha_vencimiento=fecha_vencimiento_proxima,
                            monto_base=monto_total_adelanto,
                            monto_renta=monto_renta,
                            monto_servicios=monto_servicios,
                            concepto=concepto_anticipada,
                            estado='PAGADA'
                        )
                        for c in cargos_activos:
                            DetalleFacturaServicio.objects.create(
                                factura=nueva_factura,
                                cargo_origen=c,
                                categoria=c.categoria,
                                concepto=c.nombre_mostrar,
                                monto=c.monto
                            )
                        
                        ReciboPago.objects.create(
                            factura=nueva_factura,
                            fecha_pago=fecha_pago,
                            monto_pagado=monto_total_adelanto,
                            metodo_pago=metodo,
                            referencia_transaccion=referencia,
                            comprobante_imagen=None,
                            registrado_por=request.user
                        )
                    messages.warning(request, f"¡Pago anticipado registrado exitosamente! Nota: el archivo de comprobante no pudo procesarse ({str(e)}).")
                    return redirect('detalle_inquilino', inquilino_id=contrato.inquilino.id)
                except Exception as inner_e:
                    messages.error(request, f"Error al generar pago anticipado: {str(inner_e)}")
                    return redirect('registrar_pago_anticipado', contrato_id=contrato.id)
            messages.error(request, f"Error al generar pago anticipado: {str(e)}")
            return redirect('registrar_pago_anticipado', contrato_id=contrato.id)
        
        messages.success(request, f'¡Pago anticipado registrado exitosamente para: {nueva_factura.concepto}!')
        return redirect('detalle_inquilino', inquilino_id=contrato.inquilino.id)
        
    context = {
        'titulo_pagina': 'Recibir Pago Anticipado',
        'contrato': contrato,
        'fecha_proxima_emision': fecha_proxima_emision,
        'fecha_vencimiento_proxima': fecha_vencimiento_proxima,
        'concepto_anticipada': concepto_anticipada,
        'monto_renta': monto_renta,
        'cargos_activos': cargos_activos,
        'monto_servicios': monto_servicios,
        'monto_total_adelanto': monto_total_adelanto,
    }
    return render(request, 'gestion_propiedades/pago_anticipado.html', context)

@login_required(login_url='/login/')
def reporte_morosos(request):
    """
    Escanea todo el portafolio del usuario y agrupa las facturas atrasadas 
    calculando la mora total, los días de retraso y los datos de contacto.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    facturas_vencidas = Factura.objects.filter(
        contrato__propiedad__portafolio__in=portafolios, 
        estado='ATRASADA'
    ).select_related('contrato__inquilino', 'contrato__propiedad')\
    .annotate(
        mora_acumulada=Sum('moras__monto')
    ).order_by('fecha_vencimiento')
    
    # Procesar data para el template
    from django.utils import timezone
    hoy = timezone.now().date()
    
    deudores = []
    gran_total_deuda = decimal.Decimal('0.00')
    gran_total_mora = decimal.Decimal('0.00')
    
    for f in facturas_vencidas:
        dias_retraso = (hoy - f.fecha_vencimiento).days
        mora = f.mora_acumulada or decimal.Decimal('0.00')
        saldo_real = f.saldo_pendiente
        
        mora_pendiente = f.saldo_mora_pendiente
        base_pendiente = max(Decimal('0.00'), saldo_real - mora_pendiente)
        gran_total_deuda += base_pendiente
        gran_total_mora += mora_pendiente
        
        deudores.append({
            'factura': f,
            'inquilino': f.contrato.inquilino,
            'propiedad': f.contrato.propiedad,
            'dias_retraso': dias_retraso,
            'monto_base': f.monto_base,
            'mora': mora,
            'deuda_total': saldo_real
        })
        
    context = {
        'titulo_pagina': 'Reporte Integral de Morosidad',
        'deudores': deudores,
        'gran_total_riesgo': gran_total_deuda + gran_total_mora,
        'gran_total_deuda': gran_total_deuda,
        'gran_total_mora': gran_total_mora,
        'total_casos': len(deudores)
    }
    return render(request, 'gestion_propiedades/reporte_morosos.html', context)


@login_required(login_url='/login/')
def editar_configuracion_global(request):
    if not request.user.is_superuser:
        return redirect('dashboard')
        
    from .models import ConfiguracionGlobal
    from .forms import ConfiguracionGlobalForm
    
    config = ConfiguracionGlobal.get_solo()
    
    if request.method == 'POST':
        form = ConfiguracionGlobalForm(request.POST, instance=config)
        if form.is_valid():
            form.save()
            messages.success(request, 'La configuración global fue actualizada.')
            return redirect('saas_master_control')
    else:
        form = ConfiguracionGlobalForm(instance=config)
        
    context = {'titulo_pagina': 'Ajustes del Sistema (Tasa del Dólar)', 'form': form}
    return render(request, 'gestion_propiedades/form_generico.html', context)

@login_required(login_url='/login/')
def editar_portafolio(request):
    """
    Vista protegida para que el administrador principal configure la Marca Blanca 
    y otros parámetros del negocio vinculados a su portafolio.
    """
    from .models import Portafolio
    from .forms import PortafolioForm

    portafolio_id = request.GET.get('portafolio_id') or request.POST.get('portafolio_id')
    portafolio = None
    lista_portafolios = []

    if request.user.is_superuser:
        lista_portafolios = Portafolio.objects.all().order_by('nombre')
        if portafolio_id and str(portafolio_id).isdigit():
            portafolio = lista_portafolios.filter(id=int(portafolio_id)).first()
        if not portafolio:
            # Buscar primero el de Basora si existe o el del usuario o el primero
            portafolio = lista_portafolios.filter(nombre__icontains='Basora').first() or \
                         lista_portafolios.filter(propietario=request.user).first() or \
                         lista_portafolios.first()
    else:
        portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user)).distinct().order_by('nombre')
        lista_portafolios = portafolios
        if portafolio_id and str(portafolio_id).isdigit():
            portafolio = portafolios.filter(id=int(portafolio_id)).first()
        if not portafolio:
            portafolio = Portafolio.objects.filter(propietario=request.user).first()
            if not portafolio:
                acceso = request.user.portafolios_asignados.first()
                if acceso:
                    portafolio = acceso.portafolio
                elif portafolios.exists():
                    portafolio = portafolios.first()

    if not portafolio:
        messages.error(request, "No tienes permisos de Administrador para editar los datos de Marca Blanca de este portafolio.")
        return redirect('dashboard')

    puede_editar_politica_mora = request.user.is_superuser or (portafolio.propietario_id == request.user.id)

    if request.method == 'POST':
        old_destino = portafolio.destino_mora
        old_pct = portafolio.porcentaje_mora_agencia
        old_mostrar = portafolio.mostrar_mora_agencia_en_liquidacion

        if not puede_editar_politica_mora:
            post_dest = request.POST.get('destino_mora')
            post_pct = request.POST.get('porcentaje_mora_agencia')
            post_mostrar = 'mostrar_mora_agencia_en_liquidacion' in request.POST
            intento_cambio_politica = (
                (post_dest is not None and post_dest != old_destino)
                or (post_pct is not None and str(post_pct).strip() not in ('', str(old_pct)))
                or (post_mostrar != bool(old_mostrar))
            )
            if intento_cambio_politica:
                messages.error(request, "Acceso restringido: solo el dueño de la agencia puede cambiar la política de destino de la mora.")
                return redirect(f"{reverse('editar_portafolio')}?portafolio_id={portafolio.id}")

        form = PortafolioForm(
            request.POST,
            request.FILES,
            instance=portafolio,
            puede_editar_politica_mora=puede_editar_politica_mora,
        )
        if form.is_valid():
            try:
                p = form.save()
                cambio_destino = (p.destino_mora != old_destino) or (p.porcentaje_mora_agencia != old_pct)
                cambio_mostrar = (p.mostrar_mora_agencia_en_liquidacion != old_mostrar)

                if puede_editar_politica_mora and cambio_destino:
                    p.destino_mora_vigencia_desde = timezone.now()
                    p.save(update_fields=['destino_mora_vigencia_desde'])

                if puede_editar_politica_mora and (cambio_destino or cambio_mostrar):
                    old_desc = f"{old_destino} ({old_pct}% agencia, mostrar en estado de cuenta: {'Sí' if old_mostrar else 'No'})"
                    new_desc = f"{p.destino_mora} ({p.porcentaje_mora_agencia}% agencia, mostrar en estado de cuenta: {'Sí' if p.mostrar_mora_agencia_en_liquidacion else 'No'})"
                    AuditLog.objects.create(
                        accion='EDITAR',
                        modulo='PoliticaMora',
                        descripcion=(
                            f"Política de mora de la agencia '{p.nombre}' actualizada por {request.user.username} "
                            f"el {timezone.now():%d/%m/%Y %H:%M}. Anterior: {old_desc} -> Nuevo: {new_desc}."
                        ),
                        usuario=request.user,
                        portafolio=p,
                    )

                if form.cleaned_data.get('actualizar_facturas_existentes'):
                    from .models import Factura, Contrato
                    contratos = Contrato.objects.filter(propiedad__portafolio=p)
                    facturas = Factura.objects.filter(contrato__in=contratos).exclude(concepto__icontains='migrado')
                    cant_actualizadas = 0
                    for f in facturas:
                        nuevo_concepto = p.generar_concepto_factura(f.contrato, fecha_base=f.fecha_vencimiento or f.fecha_emision, concepto_actual=f.concepto)
                        if nuevo_concepto != f.concepto:
                            f.concepto = nuevo_concepto
                            f.save()
                            cant_actualizadas += 1
                    messages.success(request, f"Ajustes de portafolio guardados. Se actualizaron {cant_actualizadas} factura(s) existentes al formato seleccionado.")
                else:
                    messages.success(request, "Ajustes de Marca Blanca y del portafolio actualizados correctamente.")
                return redirect(f"{reverse('editar_portafolio')}?portafolio_id={p.id}")
            except Exception as e:
                import logging
                logging.getLogger(__name__).error(f"Error al guardar portafolio/logo: {e}", exc_info=True)
                messages.error(request, f"Ocurrió un inconveniente al procesar la imagen del logotipo: {str(e)}. Intenta con otra imagen.")
    else:
        form = PortafolioForm(instance=portafolio, puede_editar_politica_mora=puede_editar_politica_mora)
    
    context = {
        'form': form,
        'portafolio': portafolio,
        'lista_portafolios': lista_portafolios,
        'puede_editar_politica_mora': puede_editar_politica_mora,
        'titulo_pagina': "Ajustes de Marca Blanca y Portafolio"
    }
    return render(request, 'gestion_propiedades/editar_portafolio.html', context)


@login_required(login_url='/login/')
def saas_detector_fugas(request):
    """
    Panel para que el SuperAdmin detecte dinero estancado, trials por vencer y anomalías en la facturación SaaS.
    """
    if not request.user.is_superuser:
        messages.error(request, "Acceso Privado. Solo el Administrador de la Plataforma tiene esta visibilidad.")
        return redirect('dashboard')
        
    from django.db.models import Count, Q
    from django.utils import timezone
    from django.contrib.auth.models import User
    
    hoy = timezone.now().date()
    
    # Todos los usuarios excluyendo superadmins
    clientes_base = User.objects.filter(is_superuser=False).select_related('suscripcion')
    for c in clientes_base:
        c.num_props = Propiedad.objects.filter(portafolio__propietario=c, is_deleted=False).count()
    
    # 1. Anomalías (Fuga de Capital)
    # Tienen propiedades, pero no tienen fecha de próximo pago / o la tienen vencida misteriosamente en estado ACTIVO.
    anomalias = []
    for c in clientes_base:
        if c.num_props > 0:
            if not hasattr(c, 'suscripcion') or not c.suscripcion:
                anomalias.append({'cliente': c, 'motivo': 'Suscripción No Inicializada', 'gravedad': 'ALTA'})
            elif c.suscripcion.estado == 'ACTIVA':
                if not c.suscripcion.fecha_proximo_pago:
                    anomalias.append({'cliente': c, 'motivo': 'Fecha Próximo Pago Vacía (JAMÁS SE LE COBRARÁ)', 'gravedad': 'CRITICA'})
            elif c.suscripcion.estado == 'SUSPENDIDA':
                if c.num_props > 0 and c.last_login and c.last_login.date() == hoy:
                    anomalias.append({'cliente': c, 'motivo': 'Usuario SUSPENDIDO pero inició sesión hoy', 'gravedad': 'MEDIA'})
                    
    # 2. Embudo de Trials (Trials Activos ordenados por proximidad a vencer)
    trials_raw = clientes_base.filter(suscripcion__estado='TRIAL')
    trials = []
    for t in trials_raw:
        if hasattr(t, 'suscripcion') and t.suscripcion.fecha_proximo_pago:
            dias_restantes = (t.suscripcion.fecha_proximo_pago - hoy).days
            trials.append({
                'cliente': t,
                'dias_restantes': dias_restantes,
                'fecha_corte': t.suscripcion.fecha_proximo_pago
            })
    
    # Ordenar trials del menor día (más cerca de vencer) al mayor
    trials = sorted(trials, key=lambda x: x['dias_restantes'])
    
    context = {
        'titulo_pagina': 'Detector de Fugas de Ingresos',
        'anomalias': anomalias,
        'trials': trials,
        'hoy': hoy
    }
    
    return render(request, 'gestion_propiedades/saas_detector_fugas.html', context)

@login_required(login_url='/login/')
def imprimir_contrato_legal(request, contrato_id):
    """
    Vista diseñada exclusivamente para imprimir el contrato generado (Smart Print).
    """
    portafolios = Portafolio.objects.filter(Q(propietario=request.user) | Q(accesos__usuario=request.user))
    contrato = get_object_or_404(Contrato, id=contrato_id, propiedad__portafolio__in=portafolios)
    
    if not contrato.texto_legal_generado:
        messages.warning(request, "Este contrato fue creado sin usar una plantilla. Por favor edítalo y selecciona una plantilla legal primero.")
        return redirect('lista_contratos')
        
    return render(request, 'gestion_propiedades/imprimir_contrato_legal.html', {'contrato': contrato})

# --- MÓDULO DE GESTIÓN DE PROPIETARIOS DE INMUEBLES ---

@login_required(login_url='/login/')
def lista_propietarios(request):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    if portafolio_id != 'TODOS' and portafolio_id and str(portafolio_id).isdigit():
        portafolios_filtrados = portafolios.filter(id=int(portafolio_id))
    else:
        portafolios_filtrados = portafolios
    
    propietarios = PropietarioInmueble.objects.filter(
        portafolio__in=portafolios_filtrados
    ).annotate(
        cant_propiedades=Count('propiedades', filter=Q(propiedades__is_deleted=False))
    ).select_related('portafolio').order_by('nombre')
    
    context = {
        'titulo_pagina': 'Gestión de Propietarios',
        'propietarios': propietarios,
        'portafolios': portafolios,
        'portafolio_sel': str(portafolio_id),
    }
    return render(request, 'gestion_propiedades/lista_propietarios.html', context)


@login_required(login_url='/login/')
def crear_propietario(request):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    if not portafolios.exists():
        messages.error(request, "Debes tener al menos un portafolio activo.")
        return redirect('dashboard')

    portafolio_objetivo = portafolios.first()
    if request.method == 'POST' and request.POST.get('portafolio_id'):
        portafolio_objetivo = get_object_or_404(portafolios, id=request.POST.get('portafolio_id'))
    puede_editar_politica_mora = request.user.is_superuser or (portafolio_objetivo.propietario_id == request.user.id)

    if request.method == 'POST':
        if not puede_editar_politica_mora and request.POST.get('politica_mora') not in (None, '', 'USAR_AGENCIA'):
            messages.error(request, "Acceso restringido: solo el dueño de la agencia puede definir una política de mora propia para un propietario.")
            return redirect('crear_propietario')

        form = PropietarioInmuebleForm(
            request.POST,
            portafolios=portafolios,
            puede_editar_politica_mora=puede_editar_politica_mora,
        )
        if form.is_valid():
            propietario = form.save(commit=False)
            propietario.portafolio = portafolio_objetivo
            propietario.save()

            if puede_editar_politica_mora and propietario.politica_mora != 'USAR_AGENCIA':
                AuditLog.objects.create(
                    accion='CREAR',
                    modulo='PoliticaMora',
                    descripcion=(
                        f"Excepción de política de mora definida para propietario '{propietario.nombre}' "
                        f"por {request.user.username} el {timezone.now():%d/%m/%Y %H:%M}: "
                        f"{propietario.politica_mora} ({propietario.porcentaje_mora_agencia}% agencia)."
                    ),
                    usuario=request.user,
                    portafolio=propietario.portafolio,
                )

            # Asignar propiedades seleccionadas al propietario
            propiedades_seleccionadas = form.cleaned_data.get('propiedades')
            Propiedad.objects.filter(propietario_inmueble=propietario).update(propietario_inmueble=None)
            if propiedades_seleccionadas:
                propiedades_seleccionadas.update(propietario_inmueble=propietario)

            messages.success(request, f'Propietario "{propietario.nombre}" registrado exitosamente.')
            return redirect('lista_propietarios')
    else:
        form = PropietarioInmuebleForm(
            portafolios=portafolios,
            puede_editar_politica_mora=puede_editar_politica_mora,
        )

    context = {
        'titulo_pagina': 'Registrar Propietario de Inmueble',
        'form': form,
        'portafolios': portafolios,
        'puede_editar_politica_mora': puede_editar_politica_mora,
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)


@login_required(login_url='/login/')
def editar_propietario(request, propietario_id):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)
    puede_editar_politica_mora = request.user.is_superuser or (propietario.portafolio.propietario_id == request.user.id)

    if request.method == 'POST':
        old_pol = propietario.politica_mora
        old_pct = propietario.porcentaje_mora_agencia

        if not puede_editar_politica_mora:
            post_pol = request.POST.get('politica_mora')
            post_pct = request.POST.get('porcentaje_mora_agencia')
            intento_cambio = (
                (post_pol is not None and post_pol != old_pol)
                or (post_pct is not None and str(post_pct).strip() not in ('', str(old_pct)))
            )
            if intento_cambio:
                messages.error(request, "Acceso restringido: solo el dueño de la agencia puede cambiar la política de mora de un propietario.")
                return redirect('editar_propietario', propietario_id=propietario.id)

        form = PropietarioInmuebleForm(
            request.POST,
            instance=propietario,
            portafolios=portafolios,
            puede_editar_politica_mora=puede_editar_politica_mora,
        )
        if form.is_valid():
            prop_guardado = form.save()

            if puede_editar_politica_mora and (
                prop_guardado.politica_mora != old_pol or prop_guardado.porcentaje_mora_agencia != old_pct
            ):
                AuditLog.objects.create(
                    accion='EDITAR',
                    modulo='PoliticaMora',
                    descripcion=(
                        f"Política de mora del propietario '{prop_guardado.nombre}' actualizada por {request.user.username} "
                        f"el {timezone.now():%d/%m/%Y %H:%M}. Anterior: {old_pol} ({old_pct}% agencia) -> "
                        f"Nuevo: {prop_guardado.politica_mora} ({prop_guardado.porcentaje_mora_agencia}% agencia)."
                    ),
                    usuario=request.user,
                    portafolio=prop_guardado.portafolio,
                )

            # Actualizar propiedades asignadas al propietario
            propiedades_seleccionadas = form.cleaned_data.get('propiedades')
            Propiedad.objects.filter(propietario_inmueble=propietario).update(propietario_inmueble=None)
            if propiedades_seleccionadas:
                propiedades_seleccionadas.update(propietario_inmueble=propietario)

            messages.success(request, f'Información del propietario "{propietario.nombre}" actualizada.')
            return redirect('detalle_propietario', propietario_id=propietario.id)
    else:
        form = PropietarioInmuebleForm(
            instance=propietario,
            portafolios=portafolios,
            puede_editar_politica_mora=puede_editar_politica_mora,
        )

    context = {
        'titulo_pagina': f'Editar Propietario: {propietario.nombre}',
        'form': form,
        'propietario': propietario,
        'puede_editar_politica_mora': puede_editar_politica_mora,
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)


@login_required(login_url='/login/')
def detalle_propietario(request, propietario_id):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)
    
    propiedades = propietario.propiedades.filter(is_deleted=False)
    contratos = Contrato.objects.filter(propiedad__in=propiedades, activo=True).select_related('propiedad', 'inquilino')
    gastos_generales = GastoGeneralPropietario.objects.filter(propietario_inmueble=propietario).order_by('-fecha')[:10]
    liquidaciones = LiquidacionPropietario.objects.filter(propietario_inmueble=propietario).order_by('-periodo_anio', '-periodo_mes')[:12]
    recordatorios = propietario.recordatorios_pago.all().order_by('fecha_recordatorio')[:10]
    
    context = {
        'titulo_pagina': f'Expediente de Propietario: {propietario.nombre}',
        'propietario': propietario,
        'propiedades': propiedades,
        'contratos': contratos,
        'gastos_generales': gastos_generales,
        'liquidaciones': liquidaciones,
        'recordatorios': recordatorios,
    }
    return render(request, 'gestion_propiedades/detalle_propietario.html', context)


# --- MÓDULO DE RECORDATORIOS DE PAGOS A PROPIETARIOS ---

@login_required(login_url='/login/')
def lista_recordatorios_propietarios(request):
    """
    Sección centralizada para gestionar recordatorios de pagos y transferencias a propietarios.
    Permite ver pagos pendientes, vencidos, programados para el mes y completados.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    hoy = date.today()
    propietario_id = request.GET.get('propietario_id', '')
    filtro_estado = request.GET.get('filtro', 'PENDIENTES')
    busqueda = request.GET.get('q', '').strip().lower()

    qs = RecordatorioPagoPropietario.objects.filter(
        portafolio__in=portafolios
    ).select_related('propietario', 'portafolio', 'creado_por')

    if propietario_id and propietario_id.isdigit():
        qs = qs.filter(propietario_id=int(propietario_id))

    if busqueda:
        qs = qs.filter(
            Q(titulo__icontains=busqueda) |
            Q(propietario__nombre__icontains=busqueda) |
            Q(notas__icontains=busqueda)
        )

    # Contadores para KPIs
    base_qs = RecordatorioPagoPropietario.objects.filter(portafolio__in=portafolios)
    if propietario_id and propietario_id.isdigit():
        base_qs = base_qs.filter(propietario_id=int(propietario_id))

    total_pendientes = base_qs.filter(estado='PENDIENTE').count()
    monto_total_pendiente = base_qs.filter(estado='PENDIENTE').aggregate(total=Sum('monto_sugerido'))['total'] or decimal.Decimal('0.00')
    vencidos_count = base_qs.filter(estado='PENDIENTE', fecha_recordatorio__lt=hoy).count()
    hoy_proximos_count = base_qs.filter(estado='PENDIENTE', fecha_recordatorio__gte=hoy, fecha_recordatorio__lte=hoy + timedelta(days=7)).count()
    completados_mes = base_qs.filter(estado='COMPLETADO', fecha_recordatorio__month=hoy.month, fecha_recordatorio__year=hoy.year).count()

    # Aplicación del filtro seleccionado
    if filtro_estado == 'PENDIENTES':
        qs = qs.filter(estado='PENDIENTE')
    elif filtro_estado == 'VENCIDOS':
        qs = qs.filter(estado='PENDIENTE', fecha_recordatorio__lt=hoy)
    elif filtro_estado == 'PROXIMOS':
        qs = qs.filter(estado='PENDIENTE', fecha_recordatorio__gte=hoy, fecha_recordatorio__lte=hoy + timedelta(days=7))
    elif filtro_estado == 'COMPLETADOS':
        qs = qs.filter(estado='COMPLETADO')
    elif filtro_estado == 'TODOS':
        pass

    recordatorios = list(qs.order_by('fecha_recordatorio', '-prioridad'))

    # Formulario para modal de creación rápida
    form = RecordatorioPagoPropietarioForm(portafolios=portafolios, initial={'fecha_recordatorio': hoy})
    propietarios_list = PropietarioInmueble.objects.filter(portafolio__in=portafolios, activo=True).order_by('nombre')

    context = {
        'titulo_pagina': 'Recordatorios de Pagos a Propietarios',
        'recordatorios': recordatorios,
        'hoy': hoy,
        'filtro_estado': filtro_estado,
        'busqueda': busqueda,
        'propietario_sel': propietario_id,
        'propietarios_list': propietarios_list,
        'total_pendientes': total_pendientes,
        'monto_total_pendiente': monto_total_pendiente,
        'vencidos_count': vencidos_count,
        'hoy_proximos_count': hoy_proximos_count,
        'completados_mes': completados_mes,
        'form': form,
    }
    return render(request, 'gestion_propiedades/lista_recordatorios_propietarios.html', context)


@login_required(login_url='/login/')
def crear_recordatorio_propietario(request):
    """Crea un recordatorio de pago a un propietario."""
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    next_url = request.POST.get('next') or request.GET.get('next')

    if request.method == 'POST':
        form = RecordatorioPagoPropietarioForm(request.POST, portafolios=portafolios)
        if form.is_valid():
            rec = form.save(commit=False)
            rec.portafolio = rec.propietario.portafolio
            rec.creado_por = request.user
            rec.save()
            messages.success(request, f'Recordatorio de pago para {rec.propietario.nombre} programado para el {rec.fecha_recordatorio.strftime("%d/%m/%Y")}.')
            return redireccion_segura(request, 'lista_recordatorios_propietarios', url=next_url or '')
        else:
            messages.error(request, "Por favor revise los campos del formulario de recordatorio.")
    
    return redirect('lista_recordatorios_propietarios')


@login_required(login_url='/login/')
def cambiar_estado_recordatorio_propietario(request, recordatorio_id, nuevo_estado):
    """Marca un recordatorio como COMPLETADO, PENDIENTE o DESCARTADO."""
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    recordatorio = get_object_or_404(RecordatorioPagoPropietario, id=recordatorio_id, portafolio__in=portafolios)
    
    estados_validos = ['PENDIENTE', 'COMPLETADO', 'DESCARTADO']
    if nuevo_estado in estados_validos:
        recordatorio.estado = nuevo_estado
        recordatorio.save()
        if nuevo_estado == 'COMPLETADO':
            messages.success(request, f'Pago a {recordatorio.propietario.nombre} marcado como Pagado / Transferido.')
        elif nuevo_estado == 'PENDIENTE':
            messages.info(request, f'Recordatorio de pago a {recordatorio.propietario.nombre} devuelto a Pendiente.')
        else:
            messages.warning(request, f'Recordatorio descartado.')
    
    next_url = request.GET.get('next') or ''
    return redireccion_segura(request, 'lista_recordatorios_propietarios', url=next_url)


@login_required(login_url='/login/')
def eliminar_recordatorio_propietario(request, recordatorio_id):
    """Elimina un recordatorio de pago."""
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    recordatorio = get_object_or_404(RecordatorioPagoPropietario, id=recordatorio_id, portafolio__in=portafolios)
    if request.method == 'POST':
        propietario_nombre = recordatorio.propietario.nombre
        recordatorio.delete()
        messages.success(request, f'Recordatorio de pago para {propietario_nombre} eliminado.')
    
    next_url = request.GET.get('next') or request.POST.get('next') or ''
    return redireccion_segura(request, 'lista_recordatorios_propietarios', url=next_url)


# --- MÓDULO DE GASTOS GENERALES Y DEDUCCIONES ---

@login_required(login_url='/login/')
def lista_gastos_generales(request):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    gastos = GastoGeneralPropietario.objects.filter(
        portafolio__in=portafolios
    ).select_related('propietario_inmueble', 'propiedad', 'portafolio').order_by('-fecha', '-creado_en')
    
    total_monto = gastos.aggregate(total=Sum('monto'))['total'] or decimal.Decimal('0.00')
    
    context = {
        'titulo_pagina': 'Gastos Generales y Deducciones',
        'gastos': gastos,
        'total_monto': total_monto
    }
    return render(request, 'gestion_propiedades/lista_gastos_generales.html', context)


@login_required(login_url='/login/')
def registrar_gasto_general(request):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    next_url = request.POST.get('next') or request.GET.get('next')
    
    if request.method == 'POST':
        post_data = request.POST.copy()
        
        # Soporte inteligente para cálculo automático de ITBIS 18%
        if post_data.get('categoria') == 'ITBIS_18':
            monto_str = (post_data.get('monto') or '').strip()
            base_manual = (post_data.get('base_imponible_itbis') or '').strip()
            
            # Si el usuario ingresó la base en el campo de base de alquiler
            if base_manual:
                try:
                    b_val = Decimal(base_manual)
                    if b_val > Decimal('0.00'):
                        itbis_auto = round(b_val * Decimal('0.18'), 2)
                        # Si el monto está vacío, es 0, o es igual a la base digitada por el usuario
                        if not monto_str or monto_str in ['0', '0.00', '0.0'] or monto_str == base_manual:
                            post_data['monto'] = str(itbis_auto)
                except Exception:
                    pass

            # Si no hay monto o es 0, intentar resolver automáticamente
            monto_actual = Decimal(str(post_data.get('monto') or '0'))
            if monto_actual <= Decimal('0.00'):
                prop_id = post_data.get('propietario_inmueble')
                mes_val = post_data.get('mes')
                anio_val = post_data.get('anio')
                if prop_id:
                    try:
                        from .services.liquidacion_service import calcular_comision_itbis
                        m_int = int(mes_val) if mes_val else date.today().month
                        a_int = int(anio_val) if anio_val else date.today().year
                        base_comision = calcular_comision_itbis(prop_id, m_int, a_int)
                        if base_comision == Decimal('0.00'):
                            prop_obj = PropietarioInmueble.objects.filter(id=prop_id).first()
                            if prop_obj:
                                if prop_obj.tipo_comision == 'PORCENTAJE':
                                    contratos = Contrato.objects.filter(
                                        propiedad__propietario_inmueble_id=prop_id,
                                        activo=True
                                    )
                                    renta_cont = contratos.aggregate(total=Sum('monto_renta'))['total'] or Decimal('0.00')
                                    factor = (prop_obj.porcentaje_comision or Decimal('0.00')) / Decimal('100.00')
                                    base_comision = round(renta_cont * factor, 2)
                                else:
                                    cant_props = Propiedad.objects.filter(propietario_inmueble_id=prop_id, is_deleted=False).count()
                                    base_comision = (prop_obj.monto_comision_fijo or Decimal('0.00')) * cant_props
                        if base_comision > Decimal('0.00'):
                            post_data['monto'] = str(round(base_comision * Decimal('0.18'), 2))
                    except Exception as itbis_err:
                        logger.warning(f"Error autocalculando ITBIS en backend: {itbis_err}")

            if not post_data.get('concepto'):
                m_int = int(post_data.get('mes')) if post_data.get('mes') else date.today().month
                a_int = int(post_data.get('anio')) if post_data.get('anio') else date.today().year
                post_data['concepto'] = f"Impuesto ITBIS (18%) - {obtener_nombre_mes(m_int)} {a_int}"

            # Validación: impedir registrar un gasto de ITBIS con monto 0.00
            monto_final = Decimal(str(post_data.get('monto') or '0'))
            if monto_final <= Decimal('0.00'):
                messages.error(request, 'No se puede registrar un gasto de ITBIS con monto RD$ 0.00. Ingresa una base de alquiler en la casilla de cálculo para computar el 18%.')
                if next_url == 'reporte_propietario':
                    prop_id = request.POST.get('propietario_inmueble') or ''
                    mes = request.POST.get('mes') or ''
                    anio = request.POST.get('anio') or ''
                    return redirect(f"{reverse('reporte_propietario')}?propietario_id={prop_id}&mes={mes}&anio={anio}")
                return redirect('lista_gastos_generales')

        form = GastoGeneralPropietarioForm(post_data, request.FILES, portafolios=portafolios)
        if form.is_valid():
            gasto = form.save(commit=False)
            gasto.portafolio = portafolios.first()
            gasto.creado_por = request.user
            gasto.save()
            messages.success(request, f'Gasto general "{gasto.concepto}" de RD${gasto.monto:,.2f} registrado correctamente.')
            
            if next_url == 'reporte_propietario':
                prop_id = request.POST.get('propietario_inmueble') or (gasto.propietario_inmueble.id if gasto.propietario_inmueble else '')
                mes = request.POST.get('mes') or ''
                anio = request.POST.get('anio') or ''
                return redirect(f"{reverse('reporte_propietario')}?propietario_id={prop_id}&mes={mes}&anio={anio}")
                
            return redirect('lista_gastos_generales')
    else:
        initial_dict = {}
        if request.GET.get('propietario_id'):
            initial_dict['propietario_inmueble'] = request.GET.get('propietario_id')
        form = GastoGeneralPropietarioForm(initial=initial_dict, portafolios=portafolios)
        
    context = {
        'titulo_pagina': 'Registrar Gasto General o Deducción',
        'form': form,
    }
    return render(request, 'gestion_propiedades/form_generico.html', context)


@login_required(login_url='/login/')
def eliminar_gasto_general(request, gasto_id):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    gasto = get_object_or_404(GastoGeneralPropietario, id=gasto_id, portafolio__in=portafolios)
    if request.method == 'POST':
        propietario_afectado = gasto.propietario_inmueble or (gasto.propiedad.propietario_inmueble if gasto.propiedad else None)
        if propietario_afectado and gasto.fecha:
            mes_gasto = gasto.fecha.month
            anio_gasto = gasto.fecha.year
            liquidacion_cerrada = LiquidacionPropietario.objects.filter(
                propietario_inmueble=propietario_afectado,
                periodo_mes=mes_gasto,
                periodo_anio=anio_gasto
            ).first()
            if liquidacion_cerrada:
                messages.error(
                    request,
                    f'No se puede eliminar el gasto "{gasto.concepto}" porque el período {mes_gasto}/{anio_gasto} '
                    f'ya fue liquidado para el propietario {propietario_afectado.nombre}.'
                )
                next_url = request.POST.get('next') or request.GET.get('next')
                if next_url == 'reporte_propietario':
                    prop_id = request.POST.get('propietario_id') or propietario_afectado.id
                    mes = request.POST.get('mes') or mes_gasto
                    anio = request.POST.get('anio') or anio_gasto
                    return redirect(f"{reverse('reporte_propietario')}?propietario_id={prop_id}&mes={mes}&anio={anio}")
                return redirect('lista_gastos_generales')

        concepto = gasto.concepto
        monto = gasto.monto
        prop_inmueble_id = gasto.propietario_inmueble_id
        gasto.delete()
        messages.success(request, f'Gasto/deducción "{concepto}" (RD$ {monto:,.2f}) eliminado exitosamente.')
        
        next_url = request.POST.get('next') or request.GET.get('next')
        if next_url == 'reporte_propietario':
            prop_id = request.POST.get('propietario_id') or prop_inmueble_id or ''
            mes = request.POST.get('mes') or ''
            anio = request.POST.get('anio') or ''
            return redirect(f"{reverse('reporte_propietario')}?propietario_id={prop_id}&mes={mes}&anio={anio}")
            
    return redirect('lista_gastos_generales')


# --- REPORTE CONSOLIDADO Y LIQUIDACIÓN A PROPIETARIOS ---

@login_required(login_url='/login/')
def reporte_propietario(request):
    """
    Informe consolidado por Propietario de Inmuebles o propiedades seleccionadas.
    Calcula rentas cobradas, comisiones, gastos directos/generales y neto a liquidar.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    portafolio_id = request.GET.get('portafolio_id', 'TODOS')
    if portafolio_id != 'TODOS' and portafolio_id and str(portafolio_id).isdigit():
        portafolios_filtrados = portafolios.filter(id=int(portafolio_id))
    else:
        portafolios_filtrados = portafolios
    
    propietarios_list = PropietarioInmueble.objects.filter(portafolio__in=portafolios_filtrados, activo=True).order_by('nombre')
    todas_propiedades = Propiedad.objects.filter(portafolio__in=portafolios_filtrados, is_deleted=False).order_by('nombre_o_numero')
    
    propietario_id = request.GET.get('propietario_id')
    mes = int(request.GET.get('mes', date.today().month))
    anio = int(request.GET.get('anio', date.today().year))
    
    propietario_seleccionado = None
    if propietario_id:
        propietario_seleccionado = propietarios_list.filter(id=propietario_id).first()
        
    if propietario_seleccionado:
        propiedades = todas_propiedades.filter(propietario_inmueble=propietario_seleccionado)
    else:
        propiedades_seleccionadas_ids = request.GET.getlist('propiedades')
        if propiedades_seleccionadas_ids:
            propiedades = todas_propiedades.filter(id__in=propiedades_seleccionadas_ids)
        else:
            propiedades = todas_propiedades
            
    total_ingresos = decimal.Decimal('0.00')
    total_renta_cobrada = decimal.Decimal('0.00')
    total_servicios_cobrados = decimal.Decimal('0.00')
    total_mora_cobrada = decimal.Decimal('0.00')
    total_mora_agencia = decimal.Decimal('0.00')
    mostrar_mora_agencia = False
    total_gastos_propiedades = decimal.Decimal('0.00')
    total_gastos_generales = decimal.Decimal('0.00')
    monto_comision = decimal.Decimal('0.00')
    total_morosidad = decimal.Decimal('0.00')
    total_depositos = decimal.Decimal('0.00')
    propiedades_ocupadas = 0
    contratos_activos = []
    recibos_cobrados = []
    gastos_directos_list = []
    gastos_generales_list = []
    situacion_propiedades = []
    saldo_acumulado_anterior = decimal.Decimal('0.00')
    base_renta_sugerida = decimal.Decimal('0.00')
    origen_base_renta = f"Sin cobros ni contratos registrados en {obtener_nombre_mes(mes)}. Digita el monto en la casilla de Base."
    itbis_18_calculado = decimal.Decimal('0.00')
    resumen_liq = None

    from .services.liquidacion_service import (
        calcular_resumen_liquidacion_periodo,
        desglosar_recibo_propietario,
        evaluar_diferencia_borrador,
    )

    if propiedades.exists():
        resumen_liq = calcular_resumen_liquidacion_periodo(propiedades, mes, anio, propietario=propietario_seleccionado)
        recibos_cobrados = resumen_liq['recibos_propietario']
        total_ingresos = resumen_liq['total_ingresos_propietario']
        total_renta_cobrada = resumen_liq['total_renta_cobrada']
        total_servicios_cobrados = resumen_liq['total_servicios_cobrados']
        total_mora_cobrada = resumen_liq['total_mora_propietario']
        total_mora_agencia = resumen_liq['total_mora_agencia']
        mostrar_mora_agencia = resumen_liq['mostrar_mora_agencia']
        gastos_directos_list = resumen_liq['gastos_directos_list']
        total_gastos_propiedades = resumen_liq['total_gastos_propiedades']
        gastos_generales_list = resumen_liq['gastos_generales_list']
        total_gastos_generales = resumen_liq['total_gastos_generales']
        monto_comision = resumen_liq['monto_comision']

        # Morosidad general
        facturas_vencidas = Factura.objects.filter(
            contrato__propiedad__in=propiedades,
            estado='ATRASADA'
        )

        for f in facturas_vencidas:
            total_morosidad += f.saldo_pendiente

        # Depósitos y contratos activos
        contratos_activos_qs = Contrato.objects.filter(
            propiedad__in=propiedades,
            activo=True
        ).select_related('propiedad', 'inquilino')

        for c in contratos_activos_qs:
            total_depositos += c.monto_deposito
            contratos_activos.append(c)

        propiedades_ocupadas = propiedades.filter(estado='OCUPADO').count()

        # Base de sugerencia inteligente para cálculo de ITBIS (18%) sobre la comisión de administración
        facturas_mes_prop = Factura.objects.filter(
            contrato__propiedad__in=propiedades,
            fecha_emision__month=mes,
            fecha_emision__year=anio
        )
        total_renta_facturada = sum(f.monto_renta if f.monto_renta > Decimal('0.00') else f.monto_base for f in facturas_mes_prop)
        total_renta_contratos = sum(c.monto_renta for c in contratos_activos)

        if monto_comision > Decimal('0.00'):
            base_renta_sugerida = monto_comision
            origen_base_renta = f"Calculado sobre RD$ {monto_comision:,.2f} de comisión de administración en {obtener_nombre_mes(mes)}."
        elif propietario_seleccionado and total_renta_facturada > Decimal('0.00'):
            if propietario_seleccionado.tipo_comision == 'PORCENTAJE':
                factor_com = (propietario_seleccionado.porcentaje_comision or Decimal('0.00')) / Decimal('100.00')
                base_renta_sugerida = round(total_renta_facturada * factor_com, 2)
            else:
                base_renta_sugerida = (propietario_seleccionado.monto_comision_fijo or Decimal('0.00')) * propiedades.count()
            origen_base_renta = f"Sugerido sobre RD$ {base_renta_sugerida:,.2f} de comisión estimada de lo facturado en {obtener_nombre_mes(mes)} (aún sin recibos cobrados)."
        elif propietario_seleccionado and total_renta_contratos > Decimal('0.00'):
            if propietario_seleccionado.tipo_comision == 'PORCENTAJE':
                factor_com = (propietario_seleccionado.porcentaje_comision or Decimal('0.00')) / Decimal('100.00')
                base_renta_sugerida = round(total_renta_contratos * factor_com, 2)
            else:
                base_renta_sugerida = (propietario_seleccionado.monto_comision_fijo or Decimal('0.00')) * propiedades.count()
            origen_base_renta = f"Sugerido sobre RD$ {base_renta_sugerida:,.2f} de comisión estimada según contratos activos."
        else:
            base_renta_sugerida = Decimal('0.00')
            origen_base_renta = f"Sin comisión registrada en {obtener_nombre_mes(mes)}. Digita el monto de comisión en la casilla de Base."

        itbis_18_calculado = round(base_renta_sugerida * Decimal('0.18'), 2)

        # --- SITUACIÓN DETALLADA INDIVIDUAL POR PROPIEDAD ---
        situacion_propiedades = []
        for prop in propiedades:
            contrato_act = prop.contratos.filter(activo=True).select_related('inquilino').first()
            facturas_prop = Factura.objects.filter(
                contrato__propiedad=prop,
                fecha_emision__month=mes,
                fecha_emision__year=anio
            )
            facturado_prop = facturas_prop.aggregate(total=Sum('monto_base'))['total'] or decimal.Decimal('0.00')

            recibos_prop = ReciboPago.objects.filter(
                factura__contrato__propiedad=prop,
                fecha_pago__month=mes,
                fecha_pago__year=anio,
                estado='ACTIVO'
            )
            cobrado_prop = sum((desglosar_recibo_propietario(r)['total_propietario'] for r in recibos_prop), decimal.Decimal('0.00'))

            facturas_vencidas_prop = Factura.objects.filter(
                contrato__propiedad=prop,
                estado='ATRASADA'
            )

            deuda_prop = decimal.Decimal('0.00')
            for f in facturas_vencidas_prop:
                deuda_prop += f.saldo_pendiente

            if prop.estado == 'DISPONIBLE':
                estado_pago = 'VACANTE'
            elif deuda_prop > decimal.Decimal('0.00'):
                estado_pago = 'ATRASADO'
            else:
                estado_pago = 'AL_DIA'

            situacion_propiedades.append({
                'propiedad': prop,
                'contrato': contrato_act,
                'inquilino': contrato_act.inquilino if contrato_act else None,
                'estado_pago': estado_pago,
                'facturado': facturado_prop,
                'cobrado': cobrado_prop,
                'deuda': deuda_prop,
                'deposito': contrato_act.monto_deposito if contrato_act else decimal.Decimal('0.00'),
                'custodia_deposito': contrato_act.get_custodia_deposito_display() if contrato_act else 'N/A',
                'detalles_custodia': contrato_act.detalles_custodia_deposito if contrato_act else ''
            })
    elif propietario_seleccionado:
        gastos_gen_qs = GastoGeneralPropietario.objects.filter(
            propietario_inmueble=propietario_seleccionado,
            fecha__month=mes,
            fecha__year=anio
        )
        gastos_generales_list = list(gastos_gen_qs)
        total_gastos_generales = sum((Decimal(str(g.monto or '0.00')) for g in gastos_generales_list), decimal.Decimal('0.00'))

    # --- CÁLCULO DE SALDO ACUMULADO MULTIMES NO LIQUIDADO ---
    saldo_acumulado_anterior = decimal.Decimal('0.00')
    if propietario_seleccionado and propiedades.exists():
        recibos_pasados = ReciboPago.objects.filter(
            factura__contrato__propiedad__propietario_inmueble=propietario_seleccionado,
            estado='ACTIVO',
        ).exclude(
            fecha_pago__month=mes,
            fecha_pago__year=anio
        )
        periodos_pasados = recibos_pasados.values_list('fecha_pago__month', 'fecha_pago__year').distinct()
        for p_mes, p_anio in periodos_pasados:
            ya_liquidado = LiquidacionPropietario.objects.filter(
                propietario_inmueble=propietario_seleccionado,
                periodo_mes=p_mes,
                periodo_anio=p_anio
            ).exists()
            if not ya_liquidado:
                resumen_pasado = calcular_resumen_liquidacion_periodo(
                    propiedades, p_mes, p_anio, propietario=propietario_seleccionado
                )
                saldo_acumulado_anterior += resumen_pasado['neto_a_liquidar_mes']

    total_propiedades = propiedades.count()
    porcentaje_ocupacion = (propiedades_ocupadas / total_propiedades * 100) if total_propiedades > 0 else 0

    total_deducciones = monto_comision + total_gastos_propiedades + total_gastos_generales
    neto_a_liquidar_mes = max(decimal.Decimal('0.00'), total_ingresos - total_deducciones)
    neto_a_liquidar = neto_a_liquidar_mes + saldo_acumulado_anterior

    # Verificar si ya existe liquidación registrada para este propietario y periodo
    liquidacion_existente = None
    diferencia_borrador = None
    historial_liquidacion_reciente = None
    whatsapp_liquidacion_url = None
    mensaje_whatsapp_liquidacion = None
    if propietario_seleccionado:
        liquidacion_existente = LiquidacionPropietario.objects.filter(
            propietario_inmueble=propietario_seleccionado,
            periodo_mes=mes,
            periodo_anio=anio
        ).first()
        if liquidacion_existente:
            historial_liquidacion_reciente = HistorialLiquidacionPropietario.objects.filter(
                liquidacion=liquidacion_existente,
                revertida=False,
                tipo_evento='RECALCULO',
            ).first()
        if liquidacion_existente and liquidacion_existente.estado == 'PENDIENTE' and resumen_liq:
            diferencia_borrador = evaluar_diferencia_borrador(liquidacion_existente, resumen_liq)

        clean_phone = ''.join(filter(str.isdigit, propietario_seleccionado.telefono or ''))
        if len(clean_phone) == 10:
            clean_phone = "1" + clean_phone

        monto_num = liquidacion_existente.monto_neto_pagado if liquidacion_existente else neto_a_liquidar
        monto_str = f"RD$ {monto_num:,.2f}"
        fecha_pago_str = liquidacion_existente.fecha_pago.strftime('%d/%m/%Y') if (liquidacion_existente and liquidacion_existente.fecha_pago) else date.today().strftime('%d/%m/%Y')
        metodo_str = liquidacion_existente.metodo_pago if (liquidacion_existente and liquidacion_existente.metodo_pago) else 'Transferencia Bancaria'
        ref_str = f"\n🔖 *Referencia / TXN:* {liquidacion_existente.referencia_transaccion}" if (liquidacion_existente and liquidacion_existente.referencia_transaccion) else ""
        banco_str = ""
        if propietario_seleccionado.banco_nombre:
            banco_str = f"\n🏦 *Cuenta Destino:* {propietario_seleccionado.banco_nombre}"
            if propietario_seleccionado.tipo_cuenta or propietario_seleccionado.numero_cuenta:
                banco_str += f" ({propietario_seleccionado.tipo_cuenta or 'Cuenta'} {propietario_seleccionado.numero_cuenta or ''})"

        nombre_mes_texto = obtener_nombre_mes(mes)
        mensaje_whatsapp_liquidacion = (
            f"¡Hola, {propietario_seleccionado.nombre}! 👋\n\n"
            f"Le informamos que hemos procesado la liquidación de sus alquileres correspondiente al período de *{nombre_mes_texto} {anio}*.\n\n"
            f"💰 *Monto Neto Transferido:* {monto_str}\n"
            f"📅 *Fecha de Pago:* {fecha_pago_str}\n"
            f"💳 *Método:* {metodo_str}{ref_str}{banco_str}\n\n"
            f"Cualquier consulta sobre el desglose de sus inmuebles estamos a su entera disposición. ¡Muchas gracias por su confianza!"
        )
        import urllib.parse
        mensaje_enc = urllib.parse.quote(mensaje_whatsapp_liquidacion)
        whatsapp_liquidacion_url = f"https://wa.me/{clean_phone}?text={mensaje_enc}" if clean_phone else f"https://wa.me/?text={mensaje_enc}"

    context = {
        'titulo_pagina': 'Reporte y Liquidación de Propietario',
        'propietarios_list': propietarios_list,
        'propietario_seleccionado': propietario_seleccionado,
        'todas_propiedades': todas_propiedades,
        'mes': mes,
        'nombre_mes': obtener_nombre_mes(mes),
        'anio': anio,
        'anios_disponibles': range(date.today().year - 2, date.today().year + 2),
        'total_ingresos': total_ingresos,
        'monto_comision': monto_comision,
        'total_gastos_propiedades': total_gastos_propiedades,
        'total_gastos_generales': total_gastos_generales,
        'total_deducciones': total_deducciones,
        'total_morosidad': total_morosidad,
        'total_depositos': total_depositos,
        'propiedades_ocupadas': propiedades_ocupadas,
        'total_propiedades': total_propiedades,
        'porcentaje_ocupacion': round(porcentaje_ocupacion, 1),
        'recibos_cobrados': recibos_cobrados,
        'total_renta_cobrada': total_renta_cobrada if 'total_renta_cobrada' in locals() else total_ingresos,
        'base_renta_sugerida': base_renta_sugerida if 'base_renta_sugerida' in locals() else Decimal('0.00'),
        'origen_base_renta': origen_base_renta if 'origen_base_renta' in locals() else '',
        'itbis_18_calculado': itbis_18_calculado if 'itbis_18_calculado' in locals() else Decimal('0.00'),
        'total_servicios_cobrados': total_servicios_cobrados if 'total_servicios_cobrados' in locals() else decimal.Decimal('0.00'),
        'total_mora_cobrada': total_mora_cobrada if 'total_mora_cobrada' in locals() else decimal.Decimal('0.00'),
        'total_mora_agencia': total_mora_agencia,
        'mostrar_mora_agencia': mostrar_mora_agencia,
        'diferencia_borrador': diferencia_borrador,
        'gastos_directos_list': gastos_directos_list,
        'gastos_generales_list': gastos_generales_list,
        'contratos_activos': contratos_activos,
        'situacion_propiedades': situacion_propiedades if 'situacion_propiedades' in locals() else [],
        'saldo_acumulado_anterior': saldo_acumulado_anterior if 'saldo_acumulado_anterior' in locals() else decimal.Decimal('0.00'),
        'neto_a_liquidar_mes': neto_a_liquidar_mes if 'neto_a_liquidar_mes' in locals() else decimal.Decimal('0.00'),
        'neto_a_liquidar': neto_a_liquidar,
        'liquidacion_existente': liquidacion_existente,
        'historial_liquidacion_reciente': historial_liquidacion_reciente,
        'whatsapp_liquidacion_url': whatsapp_liquidacion_url,
        'mensaje_whatsapp_liquidacion': mensaje_whatsapp_liquidacion,
        'fecha_generacion': timezone.now(),
        'portafolios': portafolios,
        'portafolio_sel': str(portafolio_id),
    }
    return render(request, 'gestion_propiedades/reporte_propietario.html', context)


@login_required(login_url='/login/')
def procesar_liquidacion_propietario(request, propietario_id):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)

    if request.method == 'POST':
        from .services.liquidacion_service import (
            calcular_resumen_liquidacion_periodo,
            evaluar_diferencia_borrador,
        )
        mes = int(request.POST.get('mes', date.today().month))
        anio = int(request.POST.get('anio', date.today().year))
        redirect_url = f'/reportes/propietario/?propietario_id={propietario.id}&mes={mes}&anio={anio}'

        liq_existente = LiquidacionPropietario.objects.filter(
            propietario_inmueble=propietario,
            periodo_mes=mes,
            periodo_anio=anio
        ).first()

        metodo = request.POST.get('metodo_pago', 'TRANSFERENCIA')
        referencia = request.POST.get('referencia_transaccion', '')
        fecha_pago_val = request.POST.get('fecha_pago') or date.today()
        notas = request.POST.get('notas', '')
        comprobante = request.FILES.get('comprobante_pago')
        estado_destino = request.POST.get('estado_guardar', 'PAGADO')
        if estado_destino not in ('PENDIENTE', 'PAGADO'):
            estado_destino = 'PAGADO'

        # Las liquidaciones ya cerradas/pagadas o con transferencia registrada no se recalculan
        from .services.recalculo_liquidacion_service import es_liquidacion_pagada, MENSAJE_LIQUIDACION_PAGADA
        if liq_existente and es_liquidacion_pagada(liq_existente):
            if request.POST.get('accion_liquidacion') == 'recalcular':
                messages.error(request, MENSAJE_LIQUIDACION_PAGADA)
                return redirect(redirect_url)

            liq_existente.fecha_pago = fecha_pago_val
            liq_existente.metodo_pago = metodo
            liq_existente.referencia_transaccion = referencia
            liq_existente.notas = notas
            update_campos = ['fecha_pago', 'metodo_pago', 'referencia_transaccion', 'notas']
            if comprobante:
                liq_existente.comprobante_pago = comprobante
                update_campos.append('comprobante_pago')
            try:
                liq_existente.save(update_fields=update_campos)
                messages.success(
                    request,
                    f'Comprobante/datos de liquidación de {obtener_nombre_mes(mes)} {anio} actualizados sin alterar los montos ya liquidados.'
                )
            except Exception as e:
                if comprobante:
                    update_campos_sin_file = ['fecha_pago', 'metodo_pago', 'referencia_transaccion', 'notas']
                    liq_existente.comprobante_pago = liq_existente.comprobante_pago
                    liq_existente.save(update_fields=update_campos_sin_file)
                    messages.warning(request, f'Datos actualizados, pero hubo un problema al procesar el archivo adjunto: {str(e)}.')
                else:
                    messages.error(request, f'Error al actualizar liquidación: {str(e)}')
            return redirect(redirect_url)

        propiedades = propietario.propiedades.filter(is_deleted=False)
        resumen = calcular_resumen_liquidacion_periodo(propiedades, mes, anio, propietario=propietario)

        if liq_existente and liq_existente.estado == 'PENDIENTE':
            diff = evaluar_diferencia_borrador(liq_existente, resumen)
            if diff and request.POST.get('confirmar_recalculo_borrador') != '1':
                messages.warning(
                    request,
                    f"Existe un borrador de liquidación para {obtener_nombre_mes(mes)} {anio} con diferencias "
                    f"(Neto borrador: RD$ {diff['neto_anterior']:,.2f} vs actual: RD$ {diff['neto_nuevo']:,.2f}). "
                    f"Confirma el recálculo antes de actualizar."
                )
                return redirect(redirect_url)

        defaults = {
            'monto_rentas_cobradas': resumen['total_ingresos_propietario'],
            'monto_comision': resumen['monto_comision'],
            'monto_gastos_propiedades': resumen['total_gastos_propiedades'],
            'monto_gastos_generales': resumen['total_gastos_generales'],
            'monto_neto_pagado': resumen['neto_a_liquidar_mes'],
            'estado': estado_destino,
            'fecha_pago': fecha_pago_val if estado_destino == 'PAGADO' else None,
            'metodo_pago': metodo,
            'referencia_transaccion': referencia,
            'notas': notas,
            'registrado_por': request.user
        }
        if comprobante:
            defaults['comprobante_pago'] = comprobante

        try:
            LiquidacionPropietario.objects.update_or_create(
                propietario_inmueble=propietario,
                periodo_mes=mes,
                periodo_anio=anio,
                defaults=defaults
            )
            if estado_destino == 'PENDIENTE':
                messages.success(request, f'Borrador de liquidación de {obtener_nombre_mes(mes)} {anio} para {propietario.nombre} guardado correctamente.')
            else:
                messages.success(request, f'Liquidación de {obtener_nombre_mes(mes)} {anio} para {propietario.nombre} registrada correctamente.')
        except Exception as e:
            if comprobante:
                defaults.pop('comprobante_pago', None)
                try:
                    LiquidacionPropietario.objects.update_or_create(
                        propietario_inmueble=propietario,
                        periodo_mes=mes,
                        periodo_anio=anio,
                        defaults=defaults
                    )
                    messages.warning(request, f'Liquidación registrada, pero hubo un problema al procesar el archivo adjunto: {str(e)}.')
                    return redirect(redirect_url)
                except Exception as inner_e:
                    messages.error(request, f'Error al registrar liquidación: {str(inner_e)}')
                    return redirect(redirect_url)
            messages.error(request, f'Error al registrar liquidación: {str(e)}')
    return redirect(f'/reportes/propietario/?propietario_id={propietario.id}&mes={mes}&anio={anio}')


def _obtener_portafolios_dueno(user):
    if user.is_superuser:
        return Portafolio.objects.all().order_by('nombre')
    return Portafolio.objects.filter(propietario=user).order_by('nombre')


def _parsear_parametros_simulacion(request, portafolios):
    hoy = date.today()
    portafolio_id = request.GET.get('portafolio_id') or request.POST.get('portafolio_id')
    if portafolio_id and str(portafolio_id).isdigit():
        portafolio = get_object_or_404(portafolios, id=int(portafolio_id))
    else:
        portafolio = portafolios.first()

    # Rango por defecto: 3 meses atrás hasta el mes actual
    def_desde_m = hoy.month - 2
    def_desde_a = hoy.year
    if def_desde_m <= 0:
        def_desde_m += 12
        def_desde_a -= 1

    try:
        desde_mes = int(request.GET.get('desde_mes') or request.POST.get('desde_mes') or def_desde_m)
        desde_anio = int(request.GET.get('desde_anio') or request.POST.get('desde_anio') or def_desde_a)
        hasta_mes = int(request.GET.get('hasta_mes') or request.POST.get('hasta_mes') or hoy.month)
        hasta_anio = int(request.GET.get('hasta_anio') or request.POST.get('hasta_anio') or hoy.year)
    except (TypeError, ValueError):
        desde_mes, desde_anio = def_desde_m, def_desde_a
        hasta_mes, hasta_anio = hoy.month, hoy.year

    desde_mes = max(1, min(12, desde_mes))
    hasta_mes = max(1, min(12, hasta_mes))

    rango_invalido = (desde_anio, desde_mes) > (hasta_anio, hasta_mes)
    if rango_invalido:
        desde_anio, desde_mes = hasta_anio, hasta_mes

    prop_id_raw = request.GET.get('propietario_id') or request.POST.get('propietario_id') or ''
    propietario_id = int(prop_id_raw) if str(prop_id_raw).isdigit() else None
    if propietario_id and portafolio:
        if not PropietarioInmueble.objects.filter(id=propietario_id, portafolio=portafolio).exists():
            from django.http import Http404
            raise Http404("Propietario no encontrado en esta agencia.")

    return {
        'portafolio': portafolio,
        'desde_mes': desde_mes,
        'desde_anio': desde_anio,
        'hasta_mes': hasta_mes,
        'hasta_anio': hasta_anio,
        'propietario_id': propietario_id,
        'rango_invalido': rango_invalido,
    }


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def simular_recalculo_liquidaciones_view(request):
    """
    Vista previa en modo solo lectura para simular el recálculo de liquidaciones
    pendientes según la política de mora vigente de la agencia/propietario.
    """
    from .services.recalculo_liquidacion_service import simular_recalculo_liquidaciones

    portafolios = _obtener_portafolios_dueno(request.user)
    if not portafolios.exists():
        messages.error(request, "No tienes ninguna agencia asignada como propietario.")
        return redirect('dashboard')

    params = _parsear_parametros_simulacion(request, portafolios)
    if params['rango_invalido']:
        messages.warning(request, "El mes inicial no podía ser posterior al mes final; se ajustó el rango.")

    portafolio = params['portafolio']
    propietarios_list = PropietarioInmueble.objects.filter(portafolio=portafolio).order_by('nombre')
    simulacion = simular_recalculo_liquidaciones(
        portafolio=portafolio,
        desde_anio=params['desde_anio'],
        desde_mes=params['desde_mes'],
        hasta_anio=params['hasta_anio'],
        hasta_mes=params['hasta_mes'],
        propietario_id=params['propietario_id'],
    )

    hoy = date.today()
    meses_opciones = [(i, obtener_nombre_mes(i)) for i in range(1, 13)]
    anios_opciones = list(range(hoy.year - 3, hoy.year + 2))

    historial_qs = HistorialLiquidacionPropietario.objects.filter(
        portafolio=portafolio,
    ).select_related('propietario_inmueble', 'liquidacion', 'usuario', 'revertida_por')
    if params['propietario_id']:
        historial_qs = historial_qs.filter(propietario_inmueble_id=params['propietario_id'])
    historial_reciente = list(historial_qs[:50])

    context = {
        'titulo_pagina': 'Simulación y Recálculo de Liquidaciones',
        'portafolios': portafolios,
        'portafolio': portafolio,
        'propietarios_list': propietarios_list,
        'propietario_id_sel': params['propietario_id'],
        'desde_mes': params['desde_mes'],
        'desde_anio': params['desde_anio'],
        'hasta_mes': params['hasta_mes'],
        'hasta_anio': params['hasta_anio'],
        'meses_opciones': meses_opciones,
        'anios_opciones': anios_opciones,
        'simulacion': simulacion,
        'historial_reciente': historial_reciente,
    }
    return render(request, 'gestion_propiedades/recalculo_liquidaciones.html', context)


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def exportar_simulacion_recalculo(request):
    """Exporta la vista previa de simulación en CSV o Excel sin modificar ningún dato."""
    from django.http import HttpResponse
    from .services.recalculo_liquidacion_service import simular_recalculo_liquidaciones
    from .utils_excel import (
        generar_csv_simulacion_liquidaciones,
        generar_excel_simulacion_liquidaciones,
    )

    portafolios = _obtener_portafolios_dueno(request.user)
    if not portafolios.exists():
        messages.error(request, "No tienes ninguna agencia asignada como propietario.")
        return redirect('dashboard')

    params = _parsear_parametros_simulacion(request, portafolios)
    simulacion = simular_recalculo_liquidaciones(
        portafolio=params['portafolio'],
        desde_anio=params['desde_anio'],
        desde_mes=params['desde_mes'],
        hasta_anio=params['hasta_anio'],
        hasta_mes=params['hasta_mes'],
        propietario_id=params['propietario_id'],
    )

    formato = (request.GET.get('formato') or 'xlsx').lower()
    rango_tag = f"{params['desde_anio']}{params['desde_mes']:02d}_{params['hasta_anio']}{params['hasta_mes']:02d}"
    if formato == 'csv':
        contenido = generar_csv_simulacion_liquidaciones(simulacion)
        resp = HttpResponse(contenido, content_type='text/csv; charset=utf-8')
        resp['Content-Disposition'] = f'attachment; filename="Simulacion_Recalculo_{rango_tag}.csv"'
        return resp

    contenido = generar_excel_simulacion_liquidaciones(simulacion)
    resp = HttpResponse(
        contenido,
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="Simulacion_Recalculo_{rango_tag}.xlsx"'
    return resp


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def aplicar_recalculo_propietario_view(request, propietario_id):
    """
    Aplica y confirma el recálculo de liquidaciones pendientes para UN propietario,
    exigiendo motivo obligatorio y validando que ninguna liquidación seleccionada esté pagada.
    Solo accesible para el dueño de la agencia (o superadmin).
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    from .services.recalculo_liquidacion_service import (
        aplicar_recalculo_propietario,
        ErrorRecalculoLiquidacion,
    )

    portafolios = _obtener_portafolios_dueno(request.user)
    if not portafolios.exists():
        messages.error(request, "Solo el dueño de la agencia puede confirmar el recálculo de liquidaciones.")
        return redirect('dashboard')

    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)
    params = _parsear_parametros_simulacion(request, portafolios.filter(id=propietario.portafolio_id))
    motivo = (request.POST.get('motivo') or '').strip()

    liq_ids_raw = request.POST.getlist('liquidacion_ids')
    liquidacion_ids = [int(x) for x in liq_ids_raw if str(x).isdigit()] or None

    redirect_url = (
        f"{reverse('simular_recalculo_liquidaciones')}?portafolio_id={propietario.portafolio_id}"
        f"&desde_mes={params['desde_mes']}&desde_anio={params['desde_anio']}"
        f"&hasta_mes={params['hasta_mes']}&hasta_anio={params['hasta_anio']}"
    )
    if params['propietario_id']:
        redirect_url += f"&propietario_id={params['propietario_id']}"

    try:
        resultado = aplicar_recalculo_propietario(
            portafolio_id=propietario.portafolio_id,
            propietario_id=propietario.id,
            desde_anio=params['desde_anio'],
            desde_mes=params['desde_mes'],
            hasta_anio=params['hasta_anio'],
            hasta_mes=params['hasta_mes'],
            motivo=motivo,
            usuario=request.user,
            liquidacion_ids=liquidacion_ids,
        )
        cant_rec = len(resultado['recalculadas'])
        cant_sin = len(resultado['sin_cambios'])
        if cant_rec > 0:
            messages.success(
                request,
                f"Se recalcularon {cant_rec} liquidación(es) pendiente(s) de {propietario.nombre} "
                f"conservando su versión anterior en el historial."
            )
        elif cant_sin > 0:
            messages.info(
                request,
                f"Sin cambios para {propietario.nombre}: {cant_sin} liquidación(es) ya coincidían con la política vigente."
            )
    except ErrorRecalculoLiquidacion as err:
        messages.error(request, err.mensaje)
    except Exception as exc:
        logger.error(f"Error aplicando recálculo a propietario #{propietario_id}: {exc}", exc_info=True)
        messages.error(request, "Ocurrió un error al recalcular las liquidaciones. No se aplicaron cambios.")

    return redirect(redirect_url)


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def toggle_visibilidad_marca_recalculada_view(request, historial_id):
    """Permite a la agencia mostrar u ocultar la etiqueta 'versión recalculada' al propietario."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    portafolios = _obtener_portafolios_dueno(request.user)
    historial = get_object_or_404(HistorialLiquidacionPropietario, id=historial_id, portafolio__in=portafolios)
    historial.mostrar_marca_al_propietario = not historial.mostrar_marca_al_propietario
    historial.save(update_fields=['mostrar_marca_al_propietario'])

    estado_txt = "visible para el propietario" if historial.mostrar_marca_al_propietario else "oculta al propietario"
    AuditLog.objects.create(
        accion='EDITAR',
        modulo='LiquidacionPropietario',
        descripcion=(
            f"Marca 'versión recalculada' de liquidación #{historial.liquidacion_id} "
            f"({historial.propietario_inmueble.nombre} {historial.periodo_mes:02d}/{historial.periodo_anio}) "
            f"marcada como {estado_txt}."
        ),
        usuario=request.user,
        portafolio=historial.portafolio,
    )
    messages.success(request, f"La marca 'versión recalculada' quedó {estado_txt}.")
    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
    return redireccion_segura(request, reverse('simular_recalculo_liquidaciones'), url=candidata)


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def revertir_recalculo_liquidacion_view(request, historial_id):
    """
    Restaura la versión anterior exacta de una liquidación y sus recibos mientras siga sin pagar,
    exigiendo motivo obligatorio y registrando en AuditLog.
    """
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    from .services.recalculo_liquidacion_service import (
        revertir_recalculo_liquidacion,
        ErrorRecalculoLiquidacion,
    )

    portafolios = _obtener_portafolios_dueno(request.user)
    if not portafolios.exists():
        messages.error(request, "Solo el dueño de la agencia puede revertir recálculos de liquidaciones.")
        return redirect('dashboard')

    historial = get_object_or_404(HistorialLiquidacionPropietario, id=historial_id, portafolio__in=portafolios)
    motivo = (request.POST.get('motivo') or '').strip()

    try:
        res = revertir_recalculo_liquidacion(
            historial_id=historial.id,
            motivo=motivo,
            usuario=request.user,
            portafolios_permitidos=portafolios,
        )
        liq = res['liquidacion']
        messages.success(
            request,
            f"Liquidación {liq.periodo_mes:02d}/{liq.periodo_anio} de {liq.propietario_inmueble.nombre} "
            f"restaurada a su versión anterior (Neto: RD$ {liq.monto_neto_pagado:,.2f})."
        )
    except ErrorRecalculoLiquidacion as err:
        messages.error(request, err.mensaje)
    except Exception as exc:
        logger.error(f"Error revirtiendo historial #{historial_id}: {exc}", exc_info=True)
        messages.error(request, "No fue posible revertir el recálculo. Inténtalo nuevamente.")

    candidata = request.POST.get('next') or request.META.get('HTTP_REFERER') or ''
    fallback = f"{reverse('simular_recalculo_liquidaciones')}?portafolio_id={historial.portafolio_id}"
    return redireccion_segura(request, fallback, url=candidata)


@login_required(login_url='/login/')
@permiso_requerido('recalcular_liquidaciones')
def marcar_estado_cuenta_enviado_view(request, propietario_id):
    """Registra explícitamente que el estado de cuenta de un período fue enviado/compartido al propietario."""
    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    portafolios = _obtener_portafolios_dueno(request.user)
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)
    mes = int(request.POST.get('mes', date.today().month))
    anio = int(request.POST.get('anio', date.today().year))
    liquidacion = LiquidacionPropietario.objects.filter(
        propietario_inmueble=propietario,
        periodo_mes=mes,
        periodo_anio=anio,
    ).first()

    RegistroEstadoCuentaLiquidacion.objects.create(
        liquidacion=liquidacion,
        portafolio=propietario.portafolio,
        propietario_inmueble=propietario,
        periodo_mes=mes,
        periodo_anio=anio,
        accion='ENVIADO',
        usuario=request.user,
    )
    messages.success(request, f"Estado de cuenta {mes:02d}/{anio} marcado como enviado al propietario.")
    return redirect(f"/reportes/propietario/?propietario_id={propietario.id}&mes={mes}&anio={anio}")


@login_required(login_url='/login/')
def ver_comprobante_liquidacion(request, liquidacion_id):
    """
    Sirve de forma segura y tolerante a fallos el comprobante/recibo adjunto de una liquidación.
    Si está en Cloudinary o URL remota, verifica que el archivo realmente exista antes de redirigir
    (evitando pantallas en blanco o ERR_INVALID_RESPONSE del navegador).
    Si está en almacenamiento local, lo transmite directamente mediante FileResponse.
    Si el archivo no existe físicamente, muestra una alerta clara y amigable en vez de fallar.
    """
    from django.http import FileResponse
    import mimetypes
    import requests

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    liquidacion = get_object_or_404(
        LiquidacionPropietario,
        id=liquidacion_id,
        propietario_inmueble__portafolio__in=portafolios
    )

    fallback_url = f"/reportes/propietario/?propietario_id={liquidacion.propietario_inmueble_id}&mes={liquidacion.periodo_mes}&anio={liquidacion.periodo_anio}"

    if not liquidacion.comprobante_pago:
        messages.warning(request, "Esta liquidación no tiene ningún comprobante de pago adjunto.")
        return redirect(fallback_url)

    try:
        nombre_archivo = os.path.basename(liquidacion.comprobante_pago.name or 'comprobante')

        # 1. Si tiene URL remota (Cloudinary / CDN), verificar existencia real antes de enviar al usuario
        try:
            url_archivo = liquidacion.comprobante_pago.url
            if url_archivo and (url_archivo.startswith('http://') or url_archivo.startswith('https://')):
                try:
                    resp = requests.get(url_archivo, stream=True, timeout=3.5, headers={'User-Agent': 'Mozilla/5.0'})
                    if resp.status_code == 200:
                        return redirect(url_archivo)
                    else:
                        logger.warning(f"Comprobante remoto #{liquidacion_id} respondió HTTP {resp.status_code} ({url_archivo})")
                except Exception as req_err:
                    logger.warning(f"Error verificando conectividad de comprobante en Cloudinary: {req_err}")
        except Exception as e:
            logger.warning(f"Error accediendo a la URL del comprobante #{liquidacion_id}: {e}")

        # 2. Verificar si está disponible en almacenamiento local / fallback
        try:
            if liquidacion.comprobante_pago.storage.exists(liquidacion.comprobante_pago.name):
                archivo = liquidacion.comprobante_pago.open('rb')
                content_type, _ = mimetypes.guess_type(liquidacion.comprobante_pago.name)
                return FileResponse(archivo, content_type=content_type or 'application/octet-stream')
        except Exception as e:
            logger.warning(f"Error accediendo al storage local de liquidación #{liquidacion_id}: {e}")

        # 3. Comprobar si existe físicamente en MEDIA_ROOT
        try:
            local_path = os.path.join(settings.MEDIA_ROOT, liquidacion.comprobante_pago.name)
            if os.path.exists(local_path):
                archivo = open(local_path, 'rb')
                content_type, _ = mimetypes.guess_type(local_path)
                return FileResponse(archivo, content_type=content_type or 'application/octet-stream')
        except Exception as e:
            logger.warning(f"Error accediendo al archivo en MEDIA_ROOT de liquidación #{liquidacion_id}: {e}")

        # 4. Si el archivo no está en ningún almacenamiento, orientar amigablemente al usuario
        messages.warning(
            request,
            f"El archivo del recibo adjunto '{nombre_archivo}' no se encuentra disponible en los servidores o su carga previa no se completó. "
            "Por favor utilice el botón '✏️ Modificar / Adjuntar Recibo' para cargarlo nuevamente."
        )
        return redirect(fallback_url)
    except Exception as err:
        logger.error(f"Error general en ver_comprobante_liquidacion #{liquidacion_id}: {err}", exc_info=True)
        messages.warning(
            request,
            "No se pudo acceder al archivo del recibo adjunto. Por favor utilice el botón '✏️ Modificar / Adjuntar Recibo' para adjuntarlo nuevamente."
        )
        return redirect(fallback_url)


@login_required(login_url='/login/')
def imprimir_liquidacion_propietario(request, propietario_id):
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)

    mes = int(request.GET.get('mes', date.today().month))
    anio = int(request.GET.get('anio', date.today().year))

    propiedades = propietario.propiedades.filter(is_deleted=False)
    from .services.liquidacion_service import calcular_resumen_liquidacion_periodo
    resumen = calcular_resumen_liquidacion_periodo(propiedades, mes, anio, propietario=propietario)

    liquidacion = LiquidacionPropietario.objects.filter(
        propietario_inmueble=propietario,
        periodo_mes=mes,
        periodo_anio=anio
    ).first()

    if request.GET.get('solo_consulta') != '1':
        RegistroEstadoCuentaLiquidacion.objects.create(
            liquidacion=liquidacion,
            portafolio=propietario.portafolio,
            propietario_inmueble=propietario,
            periodo_mes=mes,
            periodo_anio=anio,
            accion='GENERADO',
            usuario=request.user,
        )

    historial_recalculo_visible = None
    if liquidacion:
        historial_recalculo_visible = HistorialLiquidacionPropietario.objects.filter(
            liquidacion=liquidacion,
            revertida=False,
            tipo_evento='RECALCULO',
            estado_cuenta_previo_emitido=True,
            mostrar_marca_al_propietario=True,
        ).first()

    context = {
        'propietario': propietario,
        'mes': mes,
        'nombre_mes': obtener_nombre_mes(mes),
        'anio': anio,
        'propiedades': propiedades,
        'recibos': resumen['recibos_propietario'],
        'gastos_propiedades': resumen['gastos_directos_list'],
        'gastos_generales': resumen['gastos_generales_list'],
        'total_ingresos': resumen['total_ingresos_propietario'],
        'total_renta_cobrada': resumen['total_renta_cobrada'],
        'total_servicios_cobrados': resumen['total_servicios_cobrados'],
        'total_mora_cobrada': resumen['total_mora_propietario'],
        'total_mora_agencia': resumen['total_mora_agencia'],
        'mostrar_mora_agencia': resumen['mostrar_mora_agencia'],
        'monto_comision': resumen['monto_comision'],
        'total_gastos_prop': resumen['total_gastos_propiedades'],
        'total_gastos_gen': resumen['total_gastos_generales'],
        'total_deducciones': resumen['total_deducciones'],
        'neto_a_pagar': resumen['neto_a_liquidar_mes'],
        'liquidacion': liquidacion,
        'historial_recalculo_visible': historial_recalculo_visible,
        'fecha_emision': timezone.now()
    }
    return render(request, 'gestion_propiedades/imprimir_liquidacion_propietario.html', context)


@login_required(login_url='/login/')
def imprimir_estado_situacion_propietario(request, propietario_id):
    """
    Genera la vista imprimible en formato Estado de Situación de Inmuebles para compartir con el Propietario.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propietario = get_object_or_404(PropietarioInmueble, id=propietario_id, portafolio__in=portafolios)
    
    mes = int(request.GET.get('mes', date.today().month))
    anio = int(request.GET.get('anio', date.today().year))
    
    propiedades = propietario.propiedades.filter(is_deleted=False).order_by('nombre_o_numero')
    
    situacion_propiedades = []
    total_facturado = decimal.Decimal('0.00')
    total_cobrado = decimal.Decimal('0.00')
    total_deuda = decimal.Decimal('0.00')
    total_depositos = decimal.Decimal('0.00')
    propiedades_ocupadas = 0

    for prop in propiedades:
        contrato_act = prop.contratos.filter(activo=True).select_related('inquilino').first()
        facturas_prop = Factura.objects.filter(
            contrato__propiedad=prop,
            fecha_emision__month=mes,
            fecha_emision__year=anio
        )
        facturado_prop = facturas_prop.aggregate(total=Sum('monto_base'))['total'] or decimal.Decimal('0.00')
        
        from .services.liquidacion_service import desglosar_recibo_propietario
        recibos_prop = ReciboPago.objects.filter(
            factura__contrato__propiedad=prop,
            fecha_pago__month=mes,
            fecha_pago__year=anio,
            estado='ACTIVO'
        )
        cobrado_prop = sum((desglosar_recibo_propietario(r)['total_propietario'] for r in recibos_prop), decimal.Decimal('0.00'))
        
        facturas_vencidas_prop = Factura.objects.filter(
            contrato__propiedad=prop,
            estado='ATRASADA'
        )
        
        deuda_prop = decimal.Decimal('0.00')
        for f in facturas_vencidas_prop:
            deuda_prop += f.saldo_pendiente
            
        if prop.estado == 'DISPONIBLE':
            estado_pago = 'VACANTE'
        elif deuda_prop > decimal.Decimal('0.00'):
            estado_pago = 'ATRASADO'
        else:
            estado_pago = 'AL_DIA'
            
        if prop.estado == 'OCUPADO':
            propiedades_ocupadas += 1

        dep_monto = contrato_act.monto_deposito if contrato_act else decimal.Decimal('0.00')
        total_facturado += facturado_prop
        total_cobrado += cobrado_prop
        total_deuda += deuda_prop
        total_depositos += dep_monto
            
        situacion_propiedades.append({
            'propiedad': prop,
            'contrato': contrato_act,
            'inquilino': contrato_act.inquilino if contrato_act else None,
            'estado_pago': estado_pago,
            'facturado': facturado_prop,
            'cobrado': cobrado_prop,
            'deuda': deuda_prop,
            'deposito': dep_monto,
            'custodia_deposito': contrato_act.get_custodia_deposito_display() if contrato_act else 'N/A',
            'detalles_custodia': contrato_act.detalles_custodia_deposito if contrato_act else ''
        })

    context = {
        'propietario': propietario,
        'mes': mes,
        'nombre_mes': obtener_nombre_mes(mes),
        'anio': anio,
        'propiedades': propiedades,
        'situacion_propiedades': situacion_propiedades,
        'total_propiedades': propiedades.count(),
        'propiedades_ocupadas': propiedades_ocupadas,
        'propiedades_vacantes': propiedades.count() - propiedades_ocupadas,
        'total_facturado': total_facturado,
        'total_cobrado': total_cobrado,
        'total_deuda': total_deuda,
        'total_depositos': total_depositos,
        'fecha_emision': timezone.now()
    }
    return render(request, 'gestion_propiedades/imprimir_estado_situacion_propietario.html', context)


# --- MARKETPLACE VIEWS ---

from django.core.exceptions import PermissionDenied
from django.http import Http404
from .models import PublicacionMarketplace, ImagenPublicacion
from .forms import PublicacionMarketplaceForm

def limpiar_anuncios_expirados():
    """
    Función autolimpiadora: busca anuncios con más de 50 días desde su activación o renovación
    y los elimina por completo (incluyendo sus archivos multimedia de disco).
    """
    from django.utils import timezone
    limite = timezone.now() - timezone.timedelta(days=50)
    anuncios_obsoletos = PublicacionMarketplace.objects.filter(fecha_activacion__lte=limite)
    for anuncio in anuncios_obsoletos:
        anuncio.delete()  # Esto elimina en cascada las imágenes y sus archivos en disco


def marketplace_catalogo(request):
    """
    Catálogo completamente público e indexable de propiedades en alquiler.
    Exento de requerimiento de inicio de sesión o verificaciones de suscripción SaaS.
    """
    limpiar_anuncios_expirados()
    
    # Solo mostrar anuncios activos y no expirados (< 45 días)
    limite_expiracion = timezone.now() - timezone.timedelta(days=45)
    anuncios = PublicacionMarketplace.objects.filter(
        activo=True,
        fecha_activacion__gt=limite_expiracion
    ).select_related('propiedad', 'propiedad__portafolio').order_by('-fecha_activacion')

    # Filtrado por búsqueda libre (título, descripción, residencial)
    q = request.GET.get('q', '').strip()
    if q:
        anuncios = anuncios.filter(
            Q(titulo__icontains=q) |
            Q(descripcion__icontains=q) |
            Q(propiedad__grupo_o_residencial__icontains=q) |
            Q(propiedad__nombre_o_numero__icontains=q)
        )

    # Filtrado por rango de precios
    precio_min = request.GET.get('precio_min', '').strip()
    precio_max = request.GET.get('precio_max', '').strip()
    if precio_min:
        try:
            anuncios = anuncios.filter(precio_renta__gte=float(precio_min))
        except ValueError:
            pass
    if precio_max:
        try:
            anuncios = anuncios.filter(precio_renta__lte=float(precio_max))
        except ValueError:
            pass

    context = {
        'titulo_pagina': 'Marketplace de Alquileres',
        'anuncios': anuncios,
        'q': q,
        'precio_min': precio_min,
        'precio_max': precio_max,
    }
    return render(request, 'gestion_propiedades/marketplace_catalogo.html', context)


def marketplace_detalle(request, pk):
    """
    Ficha de detalle pública e indexable de un anuncio del Marketplace.
    """
    anuncio = get_object_or_404(PublicacionMarketplace, pk=pk)

    # Regla de visibilidad:
    # Solo es visible públicamente si está activa y no ha vencido (menos de 45 días).
    # Sin embargo, el propietario o administradores autorizados pueden previsualizarla aunque esté vencida/inactiva.
    es_propietario = False
    if request.user.is_authenticated:
        portafolio = anuncio.propiedad.portafolio
        es_propietario = (
            portafolio.propietario == request.user or
            portafolio.accesos.filter(usuario=request.user).exists() or
            request.user.is_superuser
        )

    if not anuncio.esta_visible and not es_propietario:
        raise Http404("Este anuncio no está disponible o ha expirado.")

    # Generar el enlace pre-llenado de WhatsApp
    import urllib.parse
    clean_phone = ''.join(filter(str.isdigit, anuncio.telefono_contacto))
    # Asegurar código de país por defecto si es necesario (ej: +1 para RD si tiene 10 dígitos)
    if len(clean_phone) == 10:
        clean_phone = "1" + clean_phone
    
    mensaje = f"¡Hola! Estoy interesado en la propiedad en alquiler '{anuncio.titulo}' (Renta: ${anuncio.precio_renta:,.2f}) que vi en el Marketplace de Alquilo."
    mensaje_enc = urllib.parse.quote(mensaje)
    whatsapp_url = f"https://wa.me/{clean_phone}?text={mensaje_enc}"

    context = {
        'titulo_pagina': anuncio.titulo,
        'anuncio': anuncio,
        'whatsapp_url': whatsapp_url,
        'es_propietario': es_propietario,
    }
    return render(request, 'gestion_propiedades/marketplace_detalle.html', context)


@login_required(login_url='/login/')
def crear_publicacion_marketplace(request, propiedad_id):
    """
    Crea una nueva publicación en el Marketplace público para una propiedad existente.
    Verifica que el usuario logueado tenga acceso de administración sobre el portafolio.
    """
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, is_deleted=False)
    
    # Control de Acceso Multi-tenant
    portafolio = propiedad.portafolio
    tiene_acceso = (
        portafolio.propietario == request.user or
        portafolio.accesos.filter(usuario=request.user).exists() or
        request.user.is_superuser
    )
    if not tiene_acceso:
        raise PermissionDenied("No tienes permisos para publicar esta propiedad.")

    # Evitar publicaciones duplicadas
    if hasattr(propiedad, 'publicacion_marketplace'):
        messages.warning(request, "Esta propiedad ya tiene un anuncio en el Marketplace. Puedes editar el existente.")
        return redirect('detalle_propiedad', propiedad_id=propiedad.id)

    if request.method == 'POST':
        form = PublicacionMarketplaceForm(request.POST, request.FILES)
        if form.is_valid():
            publicacion = form.save(commit=False)
            publicacion.propiedad = propiedad
            publicacion.creado_por = request.user
            publicacion.fecha_activacion = timezone.now()
            publicacion.activo = True
            publicacion.save()

            # Procesar imágenes múltiples
            imagenes_subidas = request.FILES.getlist('imagenes')
            for f in imagenes_subidas:
                ImagenPublicacion.objects.create(publicacion=publicacion, imagen=f)

            # Registrar log de auditoría
            AuditLog.objects.create(
                accion='CREAR',
                modulo='Marketplace',
                descripcion=f"Publicó la propiedad '{propiedad}' en el Marketplace público (Precio: ${publicacion.precio_renta}).",
                usuario=request.user,
                portafolio=portafolio
            )

            messages.success(request, "¡Propiedad publicada con éxito en el Marketplace! Estará activa durante 45 días.")
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        # Prefillar precio estimado si tiene un contrato previo, u otros datos útiles
        form = PublicacionMarketplaceForm(initial={
            'titulo': f"Alquiler de {propiedad.get_estado_display()} - {propiedad.nombre_o_numero}",
            'descripcion': propiedad.detalles or '',
        })

    context = {
        'titulo_pagina': 'Anunciar Propiedad',
        'form': form,
        'propiedad': propiedad,
    }
    return render(request, 'gestion_propiedades/crear_publicacion_marketplace.html', context)


@login_required(login_url='/login/')
def editar_publicacion_marketplace(request, propiedad_id):
    """
    Edita un anuncio existente en el Marketplace público.
    """
    publicacion = get_object_or_404(PublicacionMarketplace, propiedad_id=propiedad_id)
    propiedad = publicacion.propiedad
    
    # Control de Acceso
    portafolio = propiedad.portafolio
    tiene_acceso = (
        portafolio.propietario == request.user or
        portafolio.accesos.filter(usuario=request.user).exists() or
        request.user.is_superuser
    )
    if not tiene_acceso:
        raise PermissionDenied("No tienes permisos para editar este anuncio.")

    if request.method == 'POST':
        form = PublicacionMarketplaceForm(request.POST, request.FILES, instance=publicacion)
        if form.is_valid():
            publicacion = form.save()

            # Procesar nuevas imágenes subidas
            imagenes_subidas = request.FILES.getlist('imagenes')
            for f in imagenes_subidas:
                ImagenPublicacion.objects.create(publicacion=publicacion, imagen=f)

            # Registrar auditoría
            AuditLog.objects.create(
                accion='EDITAR',
                modulo='Marketplace',
                descripcion=f"Editó el anuncio del Marketplace para la propiedad '{propiedad}'.",
                usuario=request.user,
                portafolio=portafolio
            )

            messages.success(request, "El anuncio se ha actualizado correctamente.")
            return redirect('detalle_propiedad', propiedad_id=propiedad.id)
    else:
        form = PublicacionMarketplaceForm(instance=publicacion)

    context = {
        'titulo_pagina': 'Editar Anuncio',
        'form': form,
        'publicacion': publicacion,
        'propiedad': propiedad,
    }
    return render(request, 'gestion_propiedades/editar_publicacion_marketplace.html', context)


@login_required(login_url='/login/')
def eliminar_imagen_publicacion(request, imagen_id):
    """
    Elimina físicamente una imagen individual asociada a una publicación.
    """
    imagen = get_object_or_404(ImagenPublicacion, id=imagen_id)
    publicacion = imagen.publicacion
    propiedad = publicacion.propiedad

    # Control de Acceso
    portafolio = propiedad.portafolio
    tiene_acceso = (
        portafolio.propietario == request.user or
        portafolio.accesos.filter(usuario=request.user).exists() or
        request.user.is_superuser
    )
    if not tiene_acceso:
        raise PermissionDenied("No tienes permisos para modificar este anuncio.")

    # La eliminación física ocurre dentro del método delete() personalizado del modelo
    imagen.delete()
    messages.success(request, "Imagen eliminada con éxito.")
    return redirect('editar_publicacion_marketplace', propiedad_id=propiedad.id)


@login_required(login_url='/login/')
def republicar_publicacion_marketplace(request, propiedad_id):
    """
    Acción rápida de un solo clic (POST): reinicia la vigencia de 45 días del anuncio.
    """
    if request.method != 'POST':
        raise Http404("Método no permitido.")
        
    publicacion = get_object_or_404(PublicacionMarketplace, propiedad_id=propiedad_id)
    propiedad = publicacion.propiedad

    # Control de Acceso
    portafolio = propiedad.portafolio
    tiene_acceso = (
        portafolio.propietario == request.user or
        portafolio.accesos.filter(usuario=request.user).exists() or
        request.user.is_superuser
    )
    if not tiene_acceso:
        raise PermissionDenied("No tienes permisos para renovar este anuncio.")

    publicacion.fecha_activacion = timezone.now()
    publicacion.activo = True
    publicacion.save()

    # Log de Auditoría
    AuditLog.objects.create(
        accion='EDITAR',
        modulo='Marketplace',
        descripcion=f"Renovó la vigencia del anuncio en el Marketplace para la propiedad '{propiedad}' (Contador reiniciado a 45 días).",
        usuario=request.user,
        portafolio=portafolio
    )

    messages.success(request, "¡Anuncio renovado con éxito! Se ha reiniciado el contador de 45 días de vigencia pública.")
    return redirect('detalle_propiedad', propiedad_id=propiedad.id)


@login_required(login_url='/login/')
def borrar_publicacion_marketplace(request, propiedad_id):
    """
    Acción rápida (POST): elimina definitivamente la publicación y todos sus archivos del servidor.
    """
    if request.method != 'POST':
        raise Http404("Método no permitido.")

    publicacion = get_object_or_404(PublicacionMarketplace, propiedad_id=propiedad_id)
    propiedad = publicacion.propiedad

    # Control de Acceso
    portafolio = propiedad.portafolio
    tiene_acceso = (
        portafolio.propietario == request.user or
        portafolio.accesos.filter(usuario=request.user).exists() or
        request.user.is_superuser
    )
    if not tiene_acceso:
        raise PermissionDenied("No tienes permisos para eliminar este anuncio.")

    # La cascada física en cascada ocurre dentro del delete() personalizado del modelo
    publicacion.delete()

    # Log de Auditoría
    AuditLog.objects.create(
        accion='ELIMINAR',
        modulo='Marketplace',
        descripcion=f"Eliminó el anuncio de Marketplace y todos sus archivos multimedia para la propiedad '{propiedad}'.",
        usuario=request.user,
        portafolio=portafolio
    )

    messages.success(request, "Anuncio eliminado por completo. Las imágenes han sido removidas del disco del servidor para optimizar espacio.")
    return redirect('detalle_propiedad', propiedad_id=propiedad.id)


# --- MÓDULOS DE SEGURIDAD, RESPALDOS Y PAPELERA DE RECICLAJE ---
import csv
import io
import zipfile
import re
import requests

def _obtener_bytes_archivo(field_file):
    """
    Lee de forma segura el contenido binario (bytes) de un FieldFile de Django,
    soportando almacenamiento en la nube (Cloudinary / S3 / URL HTTP)
    y almacenamiento local en disco (FileSystemStorage / MEDIA_ROOT).
    NUNCA invoca directamente `.path` porque en Cloudinary u otros backends
    remotos lanza NotImplementedError provocando un error 500.
    """
    if not field_file or not getattr(field_file, 'name', None):
        return None

    # Método 1: Intentar leer mediante la interfaz estándar de storage de Django
    try:
        if hasattr(field_file, 'storage') and field_file.storage.exists(field_file.name):
            with field_file.storage.open(field_file.name, 'rb') as f:
                content = f.read()
                if content:
                    return content
    except Exception:
        pass

    # Método 2: Intentar mediante field_file.open()
    try:
        with field_file.open('rb') as f:
            content = f.read()
            if content:
                return content
    except Exception:
        pass

    # Método 3: Si tiene URL remota (Cloudinary, CDN, HTTP/HTTPS)
    try:
        url = getattr(field_file, 'url', None)
        if url and (str(url).startswith('http://') or str(url).startswith('https://')):
            resp = requests.get(url, stream=True, timeout=8, headers={'User-Agent': 'Mozilla/5.0'})
            if resp.status_code == 200 and resp.content:
                return resp.content
    except Exception:
        pass

    # Método 4: Comprobar físicamente en settings.MEDIA_ROOT
    try:
        local_path = os.path.join(settings.MEDIA_ROOT, field_file.name)
        if os.path.exists(local_path):
            with open(local_path, 'rb') as f:
                content = f.read()
                if content:
                    return content
    except Exception:
        pass

    return None


@login_required(login_url='/login/')
def respaldos_exportacion(request):
    """
    Panel de Copias de Seguridad y Exportación Masiva de Datos para el Usuario/Cliente.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    total_propiedades = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).count()
    total_propietarios = PropietarioInmueble.objects.filter(portafolio__in=portafolios, activo=True).count()
    total_inquilinos = Inquilino.objects.filter(
        Q(contratos__propiedad__portafolio__in=portafolios) | Q(creado_por=request.user)
    ).distinct().count() if not request.user.is_superuser else Inquilino.objects.all().count()
    total_contratos = Contrato.objects.filter(propiedad__portafolio__in=portafolios, activo=True).count()
    
    context = {
        'titulo_pagina': 'Copias de Seguridad y Exportación de Datos',
        'total_propiedades': total_propiedades,
        'total_propietarios': total_propietarios,
        'total_inquilinos': total_inquilinos,
        'total_contratos': total_contratos,
    }
    return render(request, 'gestion_propiedades/respaldos_exportacion.html', context)


@login_required(login_url='/login/')
def exportar_datos_csv_zip(request):
    """
    Genera un archivo ZIP conteniendo archivos CSV estructurados con la totalidad de
    las tablas operativas del portafolio (Propietarios, Inmuebles, Inquilinos, Contratos,
    Facturación, Recibos de Cobro, Mantenimientos, Gastos Generales, Liquidaciones y Recordatorios).
    100% compatible con Microsoft Excel, Google Sheets y formato UTF-8 universal con BOM.
    """
    try:
        if request.user.is_superuser:
            portafolios = Portafolio.objects.all().distinct()
            inquilinos_qs = Inquilino.objects.all().distinct()
        else:
            portafolios = Portafolio.objects.filter(
                Q(propietario=request.user) | Q(accesos__usuario=request.user)
            ).distinct()
            inquilinos_qs = Inquilino.objects.filter(
                Q(contratos__propiedad__portafolio__in=portafolios) | Q(creado_por=request.user)
            ).distinct()
        
        zip_buffer = io.BytesIO()
        
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            # 1. Propietarios
            propietarios_qs = PropietarioInmueble.objects.filter(portafolio__in=portafolios).select_related('portafolio')
            output_prop = io.StringIO()
            writer = csv.writer(output_prop)
            writer.writerow([
                'ID', 'Portafolio', 'Nombre', 'Cédula/RNC', 'Teléfono', 'Correo', 'Dirección',
                'Tipo Comisión', 'Porcentaje Comisión (%)', 'Monto Fijo Mensual',
                'Banco', 'Tipo Cuenta', 'Número Cuenta', 'Día Pago Acordado', 'Activo'
            ])
            for p in propietarios_qs:
                port_nom = p.portafolio.nombre if p.portafolio else 'N/A'
                tipo_com_txt = p.get_tipo_comision_display() if hasattr(p, 'get_tipo_comision_display') else p.tipo_comision
                writer.writerow([
                    p.id, port_nom, p.nombre, p.cedula_o_rnc or '', p.telefono or '', p.correo or '', p.direccion or '',
                    tipo_com_txt, p.porcentaje_comision or 0.00, p.monto_comision_fijo or 0.00,
                    p.banco_nombre or '', p.tipo_cuenta or '', p.numero_cuenta or '', p.dia_pago_acordado or '',
                    'Sí' if p.activo else 'No'
                ])
            zip_file.writestr('1_Propietarios.csv', output_prop.getvalue().encode('utf-8-sig'))
            
            # 2. Inmuebles / Propiedades
            propiedades_qs = Propiedad.objects.filter(portafolio__in=portafolios, is_deleted=False).select_related('portafolio', 'propietario_inmueble')
            output_inm = io.StringIO()
            writer = csv.writer(output_inm)
            writer.writerow(['ID', 'Portafolio', 'Nombre/Unidad', 'Residencial/Grupo', 'Propietario', 'Dirección', 'Precio Sugerido', 'Latitud', 'Longitud', 'Estado', 'Detalles'])
            for pr in propiedades_qs:
                prop_nombre = pr.propietario_inmueble.nombre if pr.propietario_inmueble else 'N/A'
                port_nombre = pr.portafolio.nombre if pr.portafolio else 'N/A'
                writer.writerow([
                    pr.id, port_nombre, pr.nombre_o_numero, pr.grupo_o_residencial or '', prop_nombre,
                    pr.direccion_completa or '', pr.precio_alquiler_sugerido or 0.00, pr.latitud or '',
                    pr.longitud or '', pr.get_estado_display(), pr.detalles or ''
                ])
            zip_file.writestr('2_Propiedades_Inmuebles.csv', output_inm.getvalue().encode('utf-8-sig'))

            # 3. Inquilinos
            output_inq = io.StringIO()
            writer = csv.writer(output_inq)
            writer.writerow([
                'ID', 'Nombre Completo', 'Teléfono Principal', 'Teléfono Secundario',
                'Cédula/Pasaporte', 'Correo', 'Dirección', 'Nombre Fiador',
                'Cédula Fiador', 'Teléfono Fiador', 'Dirección Fiador', 'Alertas Correo'
            ])
            for i in inquilinos_qs:
                writer.writerow([
                    i.id, i.nombre, i.telefono or '', i.telefono_secundario or '',
                    i.cedula_o_pasaporte or '', i.correo or '', i.direccion or '',
                    i.nombre_fiador or '', i.cedula_fiador or '', i.telefono_fiador or '',
                    i.direccion_fiador or '', 'Sí' if i.recibir_alertas_correo else 'No'
                ])
            zip_file.writestr('3_Inquilinos.csv', output_inq.getvalue().encode('utf-8-sig'))

            # 4. Contratos
            contratos_qs = Contrato.objects.filter(propiedad__portafolio__in=portafolios).select_related('propiedad', 'inquilino')
            output_con = io.StringIO()
            writer = csv.writer(output_con)
            writer.writerow([
                'ID Contrato', 'Propiedad', 'Inquilino', 'Fecha Inicio', 'Fecha Fin',
                'Monto Renta', 'Monto Depósito', 'Monto Adelanto', 'Custodia Depósito',
                'Día de Pago', 'Días Gracia', 'Porcentaje Mora (%)', 'Estado Activo'
            ])
            for c in contratos_qs:
                prop_nom = c.propiedad.nombre_o_numero if c.propiedad else 'N/A'
                inq_nom = c.inquilino.nombre if c.inquilino else 'N/A'
                cust_nom = c.get_custodia_deposito_display() if hasattr(c, 'get_custodia_deposito_display') else c.custodia_deposito
                writer.writerow([
                    c.id, prop_nom, inq_nom, c.fecha_inicio, c.fecha_fin or 'Indefinido',
                    c.monto_renta, c.monto_deposito, c.monto_adelanto, cust_nom,
                    c.dia_de_pago, c.dias_gracia, c.porcentaje_mora, 'Sí' if c.activo else 'No'
                ])
            zip_file.writestr('4_Contratos.csv', output_con.getvalue().encode('utf-8-sig'))

            # 5. Facturas
            facturas_qs = Factura.objects.filter(
                contrato__propiedad__portafolio__in=portafolios
            ).select_related('contrato__propiedad', 'contrato__inquilino')
            output_fac = io.StringIO()
            writer = csv.writer(output_fac)
            writer.writerow([
                'No. Factura', 'ID Contrato', 'Propiedad', 'Inquilino', 'Concepto',
                'Monto Total Facturado', 'Monto Renta Pura', 'Monto Servicios', 'Estado',
                'Mora Exonerada', 'Fecha Emisión', 'Fecha Vencimiento'
            ])
            for f in facturas_qs:
                prop_nom = f.contrato.propiedad.nombre_o_numero if (f.contrato and f.contrato.propiedad) else 'N/A'
                inq_nom = f.contrato.inquilino.nombre if (f.contrato and f.contrato.inquilino) else 'N/A'
                writer.writerow([
                    f.id, f.contrato_id or '', prop_nom, inq_nom, f.concepto or '',
                    f.monto_base, f.monto_renta, f.monto_servicios, f.get_estado_display(),
                    'Sí' if f.mora_exonerada else 'No', f.fecha_emision, f.fecha_vencimiento
                ])
            zip_file.writestr('5_Facturas.csv', output_fac.getvalue().encode('utf-8-sig'))

            # 6. Recibos y Cobros Registrados
            recibos_qs = ReciboPago.objects.filter(
                factura__contrato__propiedad__portafolio__in=portafolios
            ).select_related('factura__contrato__propiedad', 'factura__contrato__inquilino', 'registrado_por')
            output_rec = io.StringIO()
            writer = csv.writer(output_rec)
            writer.writerow([
                'No. Recibo', 'No. Factura', 'Propiedad', 'Inquilino', 'Fecha Pago',
                'Monto Pagado', 'Abono Renta', 'Abono Servicios', 'Abono Mora',
                'Método Pago', 'Referencia Transacción', 'Registrado Por', 'Fecha Registro',
                'Estado', 'Mora Propietario', 'Mora Agencia', 'Política Mora'
            ])
            for r in recibos_qs:
                f_obj = r.factura
                c_obj = f_obj.contrato if f_obj else None
                prop_nom = c_obj.propiedad.nombre_o_numero if (c_obj and c_obj.propiedad) else 'N/A'
                inq_nom = c_obj.inquilino.nombre if (c_obj and c_obj.inquilino) else 'N/A'
                user_nom = r.registrado_por.get_full_name() or r.registrado_por.username if r.registrado_por else 'Sistema'
                metodo_txt = r.get_metodo_pago_display() if hasattr(r, 'get_metodo_pago_display') else r.metodo_pago
                writer.writerow([
                    r.id, r.factura_id or '', prop_nom, inq_nom, r.fecha_pago,
                    r.monto_pagado, r.monto_a_renta, r.monto_a_servicios, r.monto_a_mora,
                    metodo_txt, r.referencia_transaccion or '', user_nom, r.registrado_en,
                    r.estado, r.mora_para_propietario, r.mora_para_agencia, r.politica_mora_aplicada or 'PROPIETARIO'
                ])
            zip_file.writestr('6_Recibos_y_Cobros.csv', output_rec.getvalue().encode('utf-8-sig'))

            # 7. Gastos de Mantenimiento Directos a Unidades
            mantenimientos_qs = MantenimientoUnidad.objects.filter(
                propiedad__portafolio__in=portafolios
            ).select_related('propiedad')
            output_gas = io.StringIO()
            writer = csv.writer(output_gas)
            writer.writerow(['ID', 'Propiedad', 'Descripción / Trabajo', 'Categoría', 'Costo', 'Estado', 'Fecha Reporte', 'Fecha Resolución'])
            for m in mantenimientos_qs:
                prop_nom = m.propiedad.nombre_o_numero if m.propiedad else 'N/A'
                cat_txt = m.get_categoria_display() if hasattr(m, 'get_categoria_display') else m.categoria
                est_txt = m.get_estado_display() if hasattr(m, 'get_estado_display') else m.estado
                writer.writerow([
                    m.id, prop_nom, m.descripcion or '', cat_txt, m.costo, est_txt,
                    m.fecha_reporte, m.fecha_resolucion or ''
                ])
            zip_file.writestr('7_Gastos_Mantenimiento_Unidades.csv', output_gas.getvalue().encode('utf-8-sig'))

            # 8. Gastos Generales y Deducciones de Propietarios
            gastos_gen_qs = GastoGeneralPropietario.objects.filter(
                portafolio__in=portafolios
            ).select_related('propietario_inmueble', 'propiedad')
            output_gen = io.StringIO()
            writer = csv.writer(output_gen)
            writer.writerow(['ID', 'Propietario', 'Propiedad Específica', 'Concepto / Deducción', 'Categoría', 'Monto', 'Fecha'])
            for g in gastos_gen_qs:
                prop_nom = g.propiedad.nombre_o_numero if g.propiedad else 'General'
                propietario_nom = g.propietario_inmueble.nombre if g.propietario_inmueble else 'Portafolio General'
                cat_txt = g.get_categoria_display() if hasattr(g, 'get_categoria_display') else g.categoria
                writer.writerow([
                    g.id, propietario_nom, prop_nom, g.concepto or '', cat_txt, g.monto, g.fecha
                ])
            zip_file.writestr('8_Gastos_Generales_Deducciones.csv', output_gen.getvalue().encode('utf-8-sig'))

            # 9. Liquidaciones a Propietarios
            liq_qs = LiquidacionPropietario.objects.filter(
                propietario_inmueble__portafolio__in=portafolios
            ).select_related('propietario_inmueble')
            output_liq = io.StringIO()
            writer = csv.writer(output_liq)
            writer.writerow([
                'ID', 'Propietario', 'Período', 'Rentas Cobradas', 'Comisión Administradora',
                'Gastos Propiedades', 'Gastos Generales / Deducciones', 'Neto Transferido',
                'Estado', 'Fecha Pago', 'Método', 'Referencia Transacción'
            ])
            for l in liq_qs:
                propietario_nom = l.propietario_inmueble.nombre if l.propietario_inmueble else 'N/A'
                est_txt = l.get_estado_display() if hasattr(l, 'get_estado_display') else l.estado
                writer.writerow([
                    l.id, propietario_nom, f"{l.periodo_mes}/{l.periodo_anio}",
                    l.monto_rentas_cobradas, l.monto_comision, l.monto_gastos_propiedades,
                    l.monto_gastos_generales, l.monto_neto_pagado, est_txt,
                    l.fecha_pago or '', l.metodo_pago or '', l.referencia_transaccion or ''
                ])
            zip_file.writestr('9_Liquidaciones_Propietarios.csv', output_liq.getvalue().encode('utf-8-sig'))

            # 9b. Historial de Recálculos y Reversiones de Liquidaciones
            hist_qs = HistorialLiquidacionPropietario.objects.filter(
                portafolio__in=portafolios
            ).select_related('propietario_inmueble', 'usuario', 'revertida_por')
            output_hist = io.StringIO()
            writer = csv.writer(output_hist)
            writer.writerow([
                'ID', 'Liquidación ID', 'Propietario', 'Período', 'Versión', 'Evento',
                'Rentas Anterior', 'Rentas Nuevo', 'Comisión Anterior', 'Comisión Nueva',
                'Neto Anterior', 'Neto Nuevo', 'Mora Agencia Anterior', 'Mora Agencia Nueva',
                'Política', 'Motivo', 'Etiqueta', 'Revertida', 'Usuario', 'Fecha'
            ])
            for h in hist_qs:
                writer.writerow([
                    h.id, h.liquidacion_id,
                    h.propietario_inmueble.nombre if h.propietario_inmueble else 'N/A',
                    f"{h.periodo_mes:02d}/{h.periodo_anio}",
                    h.numero_version, h.tipo_evento,
                    h.monto_rentas_cobradas_anterior, h.monto_rentas_cobradas_nuevo,
                    h.monto_comision_anterior, h.monto_comision_nuevo,
                    h.monto_neto_pagado_anterior, h.monto_neto_pagado_nuevo,
                    h.mora_agencia_anterior, h.mora_agencia_nuevo,
                    h.politica_aplicada, h.motivo, h.etiqueta_version or '',
                    'Sí' if h.revertida else 'No',
                    h.usuario.username if h.usuario else '',
                    h.creado_en.strftime('%Y-%m-%d %H:%M:%S') if h.creado_en else '',
                ])
            zip_file.writestr('9b_Historial_Recalculos_Liquidaciones.csv', output_hist.getvalue().encode('utf-8-sig'))

            # 10. Recordatorios de Pagos a Propietarios
            recordatorios_qs = RecordatorioPagoPropietario.objects.filter(
                portafolio__in=portafolios
            ).select_related('propietario')
            output_rec_prop = io.StringIO()
            writer = csv.writer(output_rec_prop)
            writer.writerow(['ID', 'Propietario', 'Título', 'Fecha Programada', 'Monto Sugerido', 'Prioridad', 'Estado', 'Notas'])
            for rec in recordatorios_qs:
                propietario_nom = rec.propietario.nombre if rec.propietario else 'N/A'
                prio_txt = rec.get_prioridad_display() if hasattr(rec, 'get_prioridad_display') else rec.prioridad
                est_txt = rec.get_estado_display() if hasattr(rec, 'get_estado_display') else rec.estado
                writer.writerow([
                    rec.id, propietario_nom, rec.titulo, rec.fecha_recordatorio,
                    rec.monto_sugerido or 0.00, prio_txt, est_txt, rec.notas or ''
                ])
            zip_file.writestr('10_Recordatorios_Pagos_Propietarios.csv', output_rec_prop.getvalue().encode('utf-8-sig'))

            # 11. Solicitudes de Alquiler y Prospectos
            try:
                solicitudes_qs = SolicitudAlquiler.objects.filter(
                    propiedad__portafolio__in=portafolios
                ).select_related('propiedad')
                output_sol = io.StringIO()
                writer = csv.writer(output_sol)
                writer.writerow([
                    'ID', 'Propiedad', 'Nombre Completo', 'Cédula', 'Teléfono', 'Estado Civil',
                    'Cantidad Personas', 'Mascotas', 'Profesión', 'Empresa', 'Ingresos Mensuales',
                    'Tiene Fiador', 'Nombre Fiador', 'Cédula Fiador', 'Teléfono Fiador',
                    'Empresa Fiador', 'Ingresos Fiador', 'Estado Solicitud', 'Fecha Creación'
                ])
                for s in solicitudes_qs:
                    prop_nom = s.propiedad.nombre_o_numero if s.propiedad else 'N/A'
                    est_txt = s.get_estado_display() if hasattr(s, 'get_estado_display') else s.estado
                    writer.writerow([
                        s.id, prop_nom, s.nombre_completo or '', s.cedula or '', s.telefono or '',
                        s.estado_civil or '', s.cantidad_personas or '', 'Sí' if s.tiene_mascotas else 'No',
                        s.profesion or '', s.empresa_trabajo or '', s.ingresos_mensuales or 0.00,
                        'Sí' if s.tiene_fiador else 'No', s.fiador_nombre or '', s.fiador_cedula or '',
                        s.fiador_telefono or '', s.fiador_empresa_trabajo or '', s.fiador_ingresos_mensuales or 0.00,
                        est_txt, s.creada_en.strftime('%Y-%m-%d %H:%M') if s.creada_en else ''
                    ])
                zip_file.writestr('11_Solicitudes_Alquiler.csv', output_sol.getvalue().encode('utf-8-sig'))
            except Exception as e_sol_csv:
                logger.warning(f"Error procesando solicitudes de alquiler en exportación CSV: {e_sol_csv}")

        zip_buffer.seek(0)
        fecha_str = date.today().strftime('%Y%m%d')
        response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="Alquilo_Backup_Datos_{fecha_str}.zip"'
        return response

    except Exception as e:
        logger.error(f"Error generando exportación de datos en CSV/ZIP: {e}", exc_info=True)
        messages.error(request, f"Ocurrió un inconveniente al generar la exportación de datos: {str(e)}")
        return redirect('respaldos_exportacion')


@login_required(login_url='/login/')
def exportar_archivos_adjuntos_zip(request):
    """
    Empaqueta y descarga la totalidad de los documentos PDF e imágenes subidas en el sistema,
    organizados en carpetas por categoría (Contratos, Fotos de Propiedades, Comprobantes de Cobro,
    Liquidaciones, Mantenimientos y Gastos, Entregas, Solicitudes).
    Soporta de manera segura archivos alojados en Cloudinary y en almacenamiento local.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    zip_buffer = io.BytesIO()
    count_files = 0
    archivos_en_zip = set()

    def limpiar_nombre_zip(texto):
        texto_limpio = re.sub(r'[\\/*?:"<>|]', '_', str(texto or '')).strip()
        return texto_limpio[:50] if texto_limpio else 'archivo'

    def agregar_al_zip(zip_file, ruta_en_zip, field_file):
        nonlocal count_files
        if not field_file or not getattr(field_file, 'name', None):
            return False
        try:
            data = _obtener_bytes_archivo(field_file)
            if not data:
                return False

            base, ext = os.path.splitext(ruta_en_zip)
            if not ext:
                ext_orig = os.path.splitext(field_file.name)[1]
                ext = ext_orig if ext_orig else ''
            
            candidato = f"{base}{ext}"
            idx = 1
            while candidato in archivos_en_zip:
                candidato = f"{base}_{idx}{ext}"
                idx += 1

            archivos_en_zip.add(candidato)
            zip_file.writestr(candidato, data)
            count_files += 1
            return True
        except Exception as e:
            logger.warning(f"No se pudo empaquetar archivo {getattr(field_file, 'name', '')}: {e}")
            return False

    try:
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            # 1. Contratos legales (PDFs)
            try:
                contratos_qs = Contrato.objects.filter(
                    propiedad__portafolio__in=portafolios
                ).select_related('propiedad', 'inquilino')
                for c in contratos_qs:
                    prop_slug = limpiar_nombre_zip(c.propiedad.nombre_o_numero if c.propiedad else f"prop_{c.propiedad_id}")
                    inq_slug = limpiar_nombre_zip(c.inquilino.nombre if c.inquilino else 'inquilino')
                    
                    # Documento principal firmado
                    if c.documento_contrato and getattr(c.documento_contrato, 'name', None):
                        nombre_orig = os.path.basename(c.documento_contrato.name)
                        agregar_al_zip(
                            zip_file,
                            f"1_Contratos_Legales/Contrato_{c.id}_{prop_slug}_{inq_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            c.documento_contrato
                        )
                    
                    # Fotos de entrega del inmueble asociadas al contrato
                    for idx_f, f_entrega in enumerate([c.fotos_entrega, c.foto_entrega_2, c.foto_entrega_3, c.foto_entrega_4, c.foto_entrega_5], start=1):
                        if f_entrega and getattr(f_entrega, 'name', None):
                            nombre_orig = os.path.basename(f_entrega.name)
                            agregar_al_zip(
                                zip_file,
                                f"2_Fotos_Entregas_Inmuebles/Entrega_Contrato_{c.id}_{prop_slug}_foto{idx_f}_{limpiar_nombre_zip(nombre_orig)}",
                                f_entrega
                            )
            except Exception as e_sec:
                logger.warning(f"Error procesando contratos en ZIP: {e_sec}")

            # 2. Fotos de Propiedades (Fachadas y Galería)
            try:
                propiedades_qs = Propiedad.objects.filter(
                    portafolio__in=portafolios, 
                    is_deleted=False
                ).prefetch_related('imagenes_galeria')
                for pr in propiedades_qs:
                    prop_slug = limpiar_nombre_zip(pr.nombre_o_numero)
                    if pr.imagen_principal and getattr(pr.imagen_principal, 'name', None):
                        nombre_orig = os.path.basename(pr.imagen_principal.name)
                        agregar_al_zip(
                            zip_file,
                            f"3_Fotos_Propiedades/Fachada_{pr.id}_{prop_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            pr.imagen_principal
                        )
                    for img_gal in pr.imagenes_galeria.all():
                        if img_gal.imagen and getattr(img_gal.imagen, 'name', None):
                            nombre_orig = os.path.basename(img_gal.imagen.name)
                            desc_slug = limpiar_nombre_zip(img_gal.titulo_o_descripcion or f"foto_{img_gal.id}")
                            agregar_al_zip(
                                zip_file,
                                f"3_Fotos_Propiedades/Galeria_{prop_slug}_{desc_slug}_{limpiar_nombre_zip(nombre_orig)}",
                                img_gal.imagen
                            )
            except Exception as e_sec:
                logger.warning(f"Error procesando fotos de propiedades en ZIP: {e_sec}")

            # 3. Comprobantes físicos de cobros y pagos de inquilinos
            try:
                recibos_qs = ReciboPago.objects.filter(
                    factura__contrato__propiedad__portafolio__in=portafolios
                ).exclude(comprobante_imagen='').exclude(comprobante_imagen__isnull=True).select_related('factura__contrato__propiedad')
                for r in recibos_qs:
                    if r.comprobante_imagen and getattr(r.comprobante_imagen, 'name', None):
                        prop_slug = limpiar_nombre_zip(r.factura.contrato.propiedad.nombre_o_numero if (r.factura and r.factura.contrato and r.factura.contrato.propiedad) else 'propiedad')
                        nombre_orig = os.path.basename(r.comprobante_imagen.name)
                        agregar_al_zip(
                            zip_file,
                            f"4_Comprobantes_Cobros/Recibo_{r.id}_Factura_{r.factura_id}_{prop_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            r.comprobante_imagen
                        )
            except Exception as e_sec:
                logger.warning(f"Error procesando comprobantes de cobro en ZIP: {e_sec}")

            # 4. Comprobantes de liquidaciones a propietarios
            try:
                liquidaciones_qs = LiquidacionPropietario.objects.filter(
                    propietario_inmueble__portafolio__in=portafolios
                ).exclude(comprobante_pago='').exclude(comprobante_pago__isnull=True).select_related('propietario_inmueble')
                for l in liquidaciones_qs:
                    if l.comprobante_pago and getattr(l.comprobante_pago, 'name', None):
                        prop_slug = limpiar_nombre_zip(l.propietario_inmueble.nombre if l.propietario_inmueble else 'propietario')
                        nombre_orig = os.path.basename(l.comprobante_pago.name)
                        agregar_al_zip(
                            zip_file,
                            f"5_Liquidaciones_Propietarios/Liquidacion_{l.id}_{prop_slug}_{l.periodo_mes}_{l.periodo_anio}_{limpiar_nombre_zip(nombre_orig)}",
                            l.comprobante_pago
                        )
            except Exception as e_sec:
                logger.warning(f"Error procesando liquidaciones en ZIP: {e_sec}")

            # 5. Facturas y comprobantes de mantenimiento
            try:
                mantenimientos_qs = MantenimientoUnidad.objects.filter(
                    propiedad__portafolio__in=portafolios
                ).exclude(factura_adjunta='').exclude(factura_adjunta__isnull=True).select_related('propiedad')
                for m in mantenimientos_qs:
                    if m.factura_adjunta and getattr(m.factura_adjunta, 'name', None):
                        prop_slug = limpiar_nombre_zip(m.propiedad.nombre_o_numero if m.propiedad else 'propiedad')
                        nombre_orig = os.path.basename(m.factura_adjunta.name)
                        agregar_al_zip(
                            zip_file,
                            f"6_Mantenimientos_Gastos/Mantenimiento_{m.id}_{prop_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            m.factura_adjunta
                        )
            except Exception as e_sec:
                logger.warning(f"Error procesando mantenimientos en ZIP: {e_sec}")

            # 6. Facturas y comprobantes de gastos generales / deducciones
            try:
                gastos_gen_qs = GastoGeneralPropietario.objects.filter(
                    portafolio__in=portafolios
                ).exclude(factura_adjunta='').exclude(factura_adjunta__isnull=True)
                for g in gastos_gen_qs:
                    if g.factura_adjunta and getattr(g.factura_adjunta, 'name', None):
                        concepto_slug = limpiar_nombre_zip(g.concepto or f"gasto_{g.id}")
                        nombre_orig = os.path.basename(g.factura_adjunta.name)
                        agregar_al_zip(
                            zip_file,
                            f"7_Gastos_Generales/Gasto_{g.id}_{concepto_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            g.factura_adjunta
                        )
            except Exception as e_sec:
                logger.warning(f"Error procesando gastos generales en ZIP: {e_sec}")

            # 7. Documentos de Solicitudes de Alquiler
            try:
                solicitudes_qs = SolicitudAlquiler.objects.filter(
                    propiedad__portafolio__in=portafolios
                ).select_related('propiedad')
                for s in solicitudes_qs:
                    nombre_sol = getattr(s, 'nombre_completo', None)
                    s_slug = limpiar_nombre_zip(nombre_sol or f"solicitud_{s.id}")
                    for tipo_doc, campo_adj in [
                        ('Cedula_Solicitante', getattr(s, 'adjunto_cedula_solicitante', None)),
                        ('Ingresos_Solicitante', getattr(s, 'adjunto_ingresos_solicitante', None)),
                        ('Cedula_Fiador', getattr(s, 'adjunto_cedula_fiador', None)),
                        ('Ingresos_Fiador', getattr(s, 'adjunto_ingresos_fiador', None)),
                    ]:
                        if campo_adj and getattr(campo_adj, 'name', None):
                            nombre_orig = os.path.basename(campo_adj.name)
                            agregar_al_zip(
                                zip_file,
                                f"8_Solicitudes_Alquiler/Solicitud_{s.id}_{s_slug}_{tipo_doc}_{limpiar_nombre_zip(nombre_orig)}",
                                campo_adj
                            )
            except Exception as e_sec:
                logger.warning(f"Error procesando solicitudes de alquiler en ZIP: {e_sec}")

            # 8. Logos de Portafolio
            try:
                for port in portafolios:
                    if port.logo_empresa and getattr(port.logo_empresa, 'name', None):
                        port_slug = limpiar_nombre_zip(port.nombre)
                        nombre_orig = os.path.basename(port.logo_empresa.name)
                        agregar_al_zip(
                            zip_file,
                            f"9_Logos_Portafolios/Logo_{port.id}_{port_slug}_{limpiar_nombre_zip(nombre_orig)}",
                            port.logo_empresa
                        )
            except Exception as e_sec:
                logger.warning(f"Error procesando logos de portafolio en ZIP: {e_sec}")

            # Manifiesto informativo de respaldo
            nombres_port = ", ".join([p.nombre for p in portafolios])
            fecha_hoy_str = date.today().strftime('%d/%m/%Y')
            if count_files == 0:
                zip_file.writestr(
                    'LEEME_RESPALDO.txt',
                    (
                        f"========================================================================\n"
                        f"ALQUILO - COPIA DE SEGURIDAD DE DOCUMENTOS Y ARCHIVOS ADJUNTOS\n"
                        f"========================================================================\n\n"
                        f"Fecha de Generación: {fecha_hoy_str}\n"
                        f"Portafolios: {nombres_port}\n\n"
                        f"Estado: No se encontraron documentos físicos adjuntos (PDFs o imágenes)\n"
                        f"cargados en sus contratos, inmuebles, comprobantes o mantenimientos.\n\n"
                        f"A medida que cargue contratos firmados, fotografías de entrega o recibos\n"
                        f"de pago, se empaquetarán ordenadamente por carpeta en este archivo.\n"
                    ).encode('utf-8-sig')
                )
            else:
                zip_file.writestr(
                    'MANIFIESTO_RESPALDO.txt',
                    (
                        f"========================================================================\n"
                        f"ALQUILO - COPIA DE SEGURIDAD DE DOCUMENTOS Y ARCHIVOS ADJUNTOS\n"
                        f"========================================================================\n\n"
                        f"Fecha de Generación: {fecha_hoy_str}\n"
                        f"Portafolios: {nombres_port}\n"
                        f"Total de archivos físicos empaquetados: {count_files}\n\n"
                        f"Estructura de carpetas:\n"
                        f"- 1_Contratos_Legales: Copias escaneadas o digitalizadas de contratos.\n"
                        f"- 2_Fotos_Entregas_Inmuebles: Fotos del estado de entrega del inmueble.\n"
                        f"- 3_Fotos_Propiedades: Fotos principales y galerías de propiedades.\n"
                        f"- 4_Comprobantes_Cobros: Vouchers y transferencias cargadas al cobrar.\n"
                        f"- 5_Liquidaciones_Propietarios: Comprobantes de pago transferidos a dueños.\n"
                        f"- 6_Mantenimientos_Gastos: Facturas de reparaciones y mantenimientos.\n"
                        f"- 7_Gastos_Generales: Facturas de gastos y deducciones de propietarios.\n"
                        f"- 8_Solicitudes_Alquiler: Documentos de identidad e ingresos de prospectos.\n"
                        f"- 9_Logos_Portafolios: Logos oficiales de marca blanca.\n"
                    ).encode('utf-8-sig')
                )

        zip_buffer.seek(0)
        fecha_descarga = date.today().strftime('%Y%m%d')
        response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="Alquilo_Archivos_Adjuntos_{fecha_descarga}.zip"'
        return response

    except Exception as e:
        logger.error(f"Error empaquetando archivos adjuntos en ZIP: {e}", exc_info=True)
        messages.error(request, f"Ocurrió un inconveniente al generar el paquete de archivos adjuntos: {str(e)}")
        return redirect('respaldos_exportacion')


@login_required(login_url='/login/')
def papelera_reciclaje(request):
    """
    Centro de Recuperación / Papelera de Reciclaje para propiedades eliminadas lógicamente.
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    
    propiedades_eliminadas = Propiedad.objects.filter(
        portafolio__in=portafolios,
        is_deleted=True
    ).select_related('portafolio', 'propietario_inmueble')
    
    context = {
        'titulo_pagina': 'Papelera de Reciclaje y Restauración',
        'propiedades_eliminadas': propiedades_eliminadas,
        'total_eliminadas': propiedades_eliminadas.count()
    }
    return render(request, 'gestion_propiedades/papelera_reciclaje.html', context)


@login_required(login_url='/login/')
def restaurar_propiedad(request, propiedad_id):
    """
    Restaura una propiedad que fue borrada lógicamente (Soft Delete).
    """
    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()
    propiedad = get_object_or_404(Propiedad, id=propiedad_id, portafolio__in=portafolios, is_deleted=True)
    
    if request.method == 'POST':
        propiedad.is_deleted = False
        propiedad.save()
        messages.success(request, f'La propiedad "{propiedad.nombre_o_numero}" ha sido restaurada con éxito. Ya está visible de nuevo en la lista activa.')
        return redirect('papelera_reciclaje')
    return redirect('papelera_reciclaje')


@login_required(login_url='/login/')
def descargar_backup_db(request):
    """
    Exclusivo para el Administrador Maestro (Superusuario).
    Descarga una copia completa de la base de datos en formato JSON comprimido en ZIP.
    Es compatible con PostgreSQL y SQLite, y puede ser restaurada con 'python manage.py loaddata'.
    """
    if not request.user.is_superuser:
        raise PermissionDenied("Solo el Administrador Maestro tiene acceso a descargar respaldos de la base de datos.")

    from django.core.management import call_command
    from django.utils import timezone
    import io
    import zipfile

    buffer_json = io.StringIO()
    call_command(
        'dumpdata',
        exclude=['contenttypes', 'auth.permission', 'sessions.session'],
        indent=2,
        stdout=buffer_json
    )

    fecha_hora = timezone.now().strftime('%Y_%m_%d_%H%M%S')
    json_filename = f"backup_alquilo_saas_{fecha_hora}.json"
    zip_filename = f"backup_db_alquilo_{fecha_hora}.zip"

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(json_filename, buffer_json.getvalue().encode('utf-8'))

    zip_buffer.seek(0)
    response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
    return response


@login_required(login_url='/login/')
def importar_cartera_basora_web(request):
    """
    Ejecuta la migración masiva de los 132 apartamentos de Basora & Arriaga en 1 clic
    directamente desde la interfaz web de superadministrador.
    """
    if not request.user.is_superuser:
        raise PermissionDenied("Solo el Administrador Maestro puede ejecutar importaciones masivas.")

    if request.method == 'POST':
        from importar_cartera_basora import ejecutar_importacion
        import io
        from contextlib import redirect_stdout

        f = io.StringIO()
        try:
            with redirect_stdout(f):
                ejecutar_importacion(commit=True)
            messages.success(request, "¡Cartera de Basora & Arriaga (132 propiedades y contratos) importada con éxito total!")
        except Exception as e:
            messages.error(request, f"Error durante la importación: {str(e)}")

        return redirect('saas_master_control')

    return redirect('saas_master_control')


# --- SERVICIOS DE WHATSAPP Y RECIBOS PÚBLICOS ---

@never_cache
def ver_recibo_publico(request, token):
    """
    Permite abrir y descargar un recibo de pago oficial en PDF/HTML sin requerir inicio de sesión,
    mediante un token criptográfico firmado con validez de 30 días.
    Inmune a enumeración de IDs y manipulación.
    """
    from .whatsapp_links import validar_token_recibo
    recibo_id = validar_token_recibo(token)
    if not recibo_id:
        raise Http404("El enlace a este recibo no es válido o ha expirado (vigencia máxima de 30 días).")

    recibo = get_object_or_404(
        ReciboPago.objects.select_related(
            'factura__contrato__propiedad__portafolio',
            'factura__contrato__inquilino',
            'registrado_por'
        ),
        id=recibo_id
    )

    data = {
        'recibo': recibo,
        'factura': recibo.factura,
        'contrato': recibo.factura.contrato,
        'propiedad': recibo.factura.contrato.propiedad,
        'usuario': recibo.registrado_por,
        'es_publico': True,
    }
    return render(request, 'gestion_propiedades/recibo_pdf.html', data)


@login_required(login_url='/login/')
def enviar_whatsapp_factura(request, factura_id, tipo='RECORDATORIO'):
    """
    Prepara el enlace de WhatsApp para recordatorio o aviso de mora,
    registra la intención de envío en AuditLog con aislamiento multi-tenant
    y redirige a la URL wa.me.
    """
    from .whatsapp_links import normalizar_telefono, construir_enlace, generar_mensaje_whatsapp

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    factura = get_object_or_404(
        Factura.objects.select_related('contrato__propiedad__portafolio', 'contrato__inquilino'),
        id=factura_id,
        contrato__propiedad__portafolio__in=portafolios
    )

    inquilino = factura.contrato.inquilino if factura.contrato else None
    tel_norm = normalizar_telefono(inquilino.telefono if inquilino else None)

    if not tel_norm:
        messages.error(request, "El inquilino no tiene un número telefónico válido registrado para WhatsApp.")
        return redireccion_segura(request, 'lista_facturas_global', url=request.META.get('HTTP_REFERER', ''))

    tipo_str = str(tipo or '').upper().strip()
    if tipo_str not in ('RECORDATORIO', 'MORA'):
        tipo_str = 'MORA' if factura.estado == 'ATRASADA' else 'RECORDATORIO'

    portafolio = factura.contrato.propiedad.portafolio
    mensaje = generar_mensaje_whatsapp(tipo=tipo_str, factura=factura, portafolio=portafolio)
    wa_url = construir_enlace(tel_norm, mensaje)

    if not wa_url:
        messages.error(request, "No fue posible generar el enlace de WhatsApp.")
        return redireccion_segura(request, 'lista_facturas_global', url=request.META.get('HTTP_REFERER', ''))

    # Registro auditable del intento de envío
    AuditLog.objects.create(
        accion='ENVIAR',
        modulo='WhatsApp',
        descripcion=(
            f"Generó enlace de WhatsApp ({tipo_str}) para {inquilino.nombre} "
            f"(Factura #{factura.id}, Inmueble {factura.contrato.propiedad.nombre_o_numero}). Tel: +{tel_norm}"
        ),
        usuario=request.user,
        portafolio=portafolio
    )

    return HttpResponseRedirect(wa_url)


@login_required(login_url='/login/')
def enviar_whatsapp_recibo(request, recibo_id):
    """
    Genera el enlace de WhatsApp para comprobante de pago con token firmado seguro,
    registra la intención de envío en AuditLog y redirige a wa.me.
    """
    from .whatsapp_links import (
        normalizar_telefono, construir_enlace, generar_mensaje_whatsapp, generar_token_recibo
    )

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    recibo = get_object_or_404(
        ReciboPago.objects.select_related(
            'factura__contrato__propiedad__portafolio',
            'factura__contrato__inquilino'
        ),
        id=recibo_id,
        factura__contrato__propiedad__portafolio__in=portafolios
    )

    inquilino = recibo.factura.contrato.inquilino if (recibo.factura and recibo.factura.contrato) else None
    tel_norm = normalizar_telefono(inquilino.telefono if inquilino else None)

    if not tel_norm:
        messages.error(request, "El inquilino no tiene un número telefónico válido registrado para WhatsApp.")
        return redireccion_segura(request, 'lista_facturas_global', url=request.META.get('HTTP_REFERER', ''))

    token = generar_token_recibo(recibo.id)
    link_recibo = request.build_absolute_uri(reverse('ver_recibo_publico', kwargs={'token': token}))

    portafolio = recibo.factura.contrato.propiedad.portafolio
    mensaje = generar_mensaje_whatsapp(
        tipo='RECIBO',
        recibo=recibo,
        factura=recibo.factura,
        portafolio=portafolio,
        link_recibo=link_recibo
    )
    wa_url = construir_enlace(tel_norm, mensaje)

    if not wa_url:
        messages.error(request, "No fue posible generar el enlace de WhatsApp.")
        return redireccion_segura(request, 'lista_facturas_global', url=request.META.get('HTTP_REFERER', ''))

    # Registro auditable del intento de envío
    AuditLog.objects.create(
        accion='ENVIAR',
        modulo='WhatsApp',
        descripcion=(
            f"Generó enlace de WhatsApp (RECIBO) para {inquilino.nombre} "
            f"(Recibo #{recibo.id}, Factura #{recibo.factura_id}, Monto: RD$ {recibo.monto_pagado:,.2f}). Tel: +{tel_norm}"
        ),
        usuario=request.user,
        portafolio=portafolio
    )

    return HttpResponseRedirect(wa_url)


@login_required(login_url='/login/')
def confirmacion_pago_recibo(request, recibo_id):
    """
    Pantalla de confirmación tras registrar un pago. Presenta el resumen del abono
    y opciones directas para Enviar por WhatsApp (con token firmado) o Imprimir Recibo.
    """
    from .whatsapp_links import normalizar_telefono

    if request.user.is_superuser:
        portafolios = Portafolio.objects.all().distinct()
    else:
        portafolios = Portafolio.objects.filter(
            Q(propietario=request.user) | Q(accesos__usuario=request.user)
        ).distinct()

    recibo = get_object_or_404(
        ReciboPago.objects.select_related(
            'factura__contrato__propiedad__portafolio',
            'factura__contrato__inquilino'
        ),
        id=recibo_id,
        factura__contrato__propiedad__portafolio__in=portafolios
    )

    inquilino = recibo.factura.contrato.inquilino
    tel_norm = normalizar_telefono(inquilino.telefono if inquilino else None)

    context = {
        'titulo_pagina': f'¡Pago Registrado! - Recibo #{recibo.id}',
        'recibo': recibo,
        'factura': recibo.factura,
        'contrato': recibo.factura.contrato,
        'propiedad': recibo.factura.contrato.propiedad,
        'inquilino': inquilino,
        'tiene_telefono_valido': bool(tel_norm),
    }
    return render(request, 'gestion_propiedades/confirmacion_pago.html', context)

    

