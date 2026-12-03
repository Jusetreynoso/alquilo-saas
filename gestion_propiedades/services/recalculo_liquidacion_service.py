from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.db.models import Q, Max
from django.utils import timezone
from ..models import (
    Portafolio,
    PropietarioInmueble,
    Propiedad,
    ReciboPago,
    MantenimientoUnidad,
    GastoGeneralPropietario,
    LiquidacionPropietario,
    HistorialLiquidacionPropietario,
    HistorialMoraReciboPago,
    RegistroEstadoCuentaLiquidacion,
    AuditLog,
)
from .liquidacion_service import calcular_resumen_liquidacion_periodo

CERO = Decimal('0.00')
MENSAJE_LIQUIDACION_PAGADA = "Esta liquidación ya fue pagada al propietario y no se puede recalcular"


class ErrorRecalculoLiquidacion(Exception):
    def __init__(self, mensaje, codigo='ERROR_RECALCULO'):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo = codigo


def cuantizar_dinero(valor):
    return Decimal(str(valor or '0.00')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def es_liquidacion_pagada(liquidacion):
    """
    Determina si una liquidación ya fue pagada o tiene transferencia registrada.
    Solo las liquidaciones en estado PENDIENTE y sin fecha/referencia/comprobante de pago
    son elegibles para recálculo o reversión.
    """
    if not liquidacion:
        return False
    if liquidacion.estado == 'PAGADO':
        return True
    if liquidacion.fecha_pago is not None:
        return True
    if (liquidacion.referencia_transaccion or '').strip():
        return True
    if liquidacion.comprobante_pago and getattr(liquidacion.comprobante_pago, 'name', ''):
        return True
    return False


def motivo_exclusion_liquidacion(liquidacion):
    if not liquidacion:
        return ""
    razones = []
    if liquidacion.estado == 'PAGADO':
        razones.append("estado PAGADO")
    if liquidacion.fecha_pago is not None:
        razones.append(f"fecha de pago {liquidacion.fecha_pago.strftime('%d/%m/%Y')}")
    if (liquidacion.referencia_transaccion or '').strip():
        razones.append(f"referencia {liquidacion.referencia_transaccion.strip()}")
    if liquidacion.comprobante_pago and getattr(liquidacion.comprobante_pago, 'name', ''):
        razones.append("comprobante adjunto")
    return ", ".join(razones)


def calcular_reparto_mora_con_politica(monto_mora, destino, porcentaje_agencia):
    """
    Reparte `monto_mora` entre propietario y agencia según `(destino, porcentaje_agencia)`
    garantizando cuadre exacto al centavo: mora_prop + mora_ag == mora_total.
    """
    mora_val = cuantizar_dinero(monto_mora)
    if mora_val <= CERO:
        return (CERO, CERO, destino or 'PROPIETARIO', cuantizar_dinero(porcentaje_agencia))

    if destino == 'AGENCIA':
        return (CERO, mora_val, 'AGENCIA', Decimal('100.00'))

    if destino == 'COMPARTIDA':
        pct = max(CERO, min(Decimal('100.00'), cuantizar_dinero(porcentaje_agencia)))
        m_ag = (mora_val * pct / Decimal('100.00')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        m_prop = mora_val - m_ag
        return (m_prop, m_ag, 'COMPARTIDA', pct)

    return (mora_val, CERO, 'PROPIETARIO', CERO)


def generar_meses_rango(desde_anio, desde_mes, hasta_anio, hasta_mes):
    """Genera lista ordenada de tuplas (anio, mes) inclusive."""
    meses = []
    y, m = int(desde_anio), int(desde_mes)
    end_y, end_m = int(hasta_anio), int(hasta_mes)
    while (y, m) <= (end_y, end_m):
        meses.append((y, m))
        if m == 12:
            y += 1
            m = 1
        else:
            m += 1
    return meses


def reconstruir_imputacion_recibo(recibo):
    """
    Reconstruye o valida la porción de mora, servicios y renta de un ReciboPago (solo lectura).
    Retorna dict con:
      - monto_a_mora, monto_a_servicios, monto_a_renta
      - fue_reconstruido (bool)
      - requiere_revision_manual (bool)
      - motivo_revision (str)
    """
    if not recibo or recibo.estado != 'ACTIVO':
        return {
            'monto_a_mora': CERO,
            'monto_a_servicios': CERO,
            'monto_a_renta': CERO,
            'fue_reconstruido': False,
            'requiere_revision_manual': False,
            'motivo_revision': '',
        }

    m_pagado = cuantizar_dinero(recibo.monto_pagado)
    m_mora_guardado = cuantizar_dinero(recibo.monto_a_mora)
    m_serv_guardado = cuantizar_dinero(recibo.monto_a_servicios)
    m_renta_guardado = cuantizar_dinero(recibo.monto_a_renta)

    factura = recibo.factura
    if not factura:
        return {
            'monto_a_mora': m_mora_guardado,
            'monto_a_servicios': m_serv_guardado,
            'monto_a_renta': m_renta_guardado if m_renta_guardado > CERO else m_pagado,
            'fue_reconstruido': False,
            'requiere_revision_manual': False,
            'motivo_revision': '',
        }

    total_mora_fact = cuantizar_dinero(factura.total_mora)
    total_serv_fact = cuantizar_dinero(factura.total_servicios)
    total_renta_fact = cuantizar_dinero(factura.total_renta)
    motivos = []

    recibos_activos = list(factura.recibos.filter(estado='ACTIVO').order_by('fecha_pago', 'id'))
    tiene_anulados = factura.recibos.filter(estado='ANULADO').exists()
    cargos_mora = list(factura.moras.all())

    # Caso 1: El recibo ya tiene monto_a_mora guardado (> 0)
    if m_mora_guardado > CERO:
        if factura.mora_exonerada and total_mora_fact == CERO:
            motivos.append("Factura con mora exonerada posteriormente")
        else:
            suma_mora_recibos = sum((cuantizar_dinero(r.monto_a_mora) for r in recibos_activos), CERO)
            if suma_mora_recibos > total_mora_fact:
                motivos.append("La mora imputada supera los cargos de mora actuales de la factura")

        return {
            'monto_a_mora': m_mora_guardado,
            'monto_a_servicios': m_serv_guardado,
            'monto_a_renta': m_renta_guardado,
            'fue_reconstruido': False,
            'requiere_revision_manual': bool(motivos),
            'motivo_revision': '; '.join(motivos),
        }

    # Caso 2: El recibo tiene monto_a_mora == 0 y la factura tampoco tiene mora ni exoneración
    if total_mora_fact == CERO and not factura.mora_exonerada:
        renta_final = m_renta_guardado
        if renta_final == CERO and m_serv_guardado == CERO and m_pagado > CERO:
            renta_final = m_pagado
        return {
            'monto_a_mora': CERO,
            'monto_a_servicios': m_serv_guardado,
            'monto_a_renta': renta_final,
            'fue_reconstruido': False,
            'requiere_revision_manual': False,
            'motivo_revision': '',
        }

    # Caso 3: Factura con mora exonerada y recibo sin monto_a_mora
    if factura.mora_exonerada and total_mora_fact == CERO:
        if not (recibo.politica_mora_aplicada or '').strip():
            if m_pagado > (total_renta_fact + total_serv_fact):
                motivos.append("Mora exonerada en factura con pago histórico superior a renta y servicios")
            elif m_pagado < (total_renta_fact + total_serv_fact):
                motivos.append("Abono parcial histórico en factura con mora exonerada")

        renta_final = m_renta_guardado
        if renta_final == CERO and m_serv_guardado == CERO and m_pagado > CERO:
            renta_final = m_pagado
        return {
            'monto_a_mora': CERO,
            'monto_a_servicios': m_serv_guardado,
            'monto_a_renta': renta_final,
            'fue_reconstruido': False,
            'requiere_revision_manual': bool(motivos),
            'motivo_revision': '; '.join(motivos),
        }

    # Caso 4: Factura tiene CargoMora > 0 pero este recibo tiene monto_a_mora == 0
    # Si ya tenía politica_mora_aplicada, el cálculo original era explícito (ej. un recibo anterior ya pagó la mora)
    if (recibo.politica_mora_aplicada or '').strip():
        return {
            'monto_a_mora': CERO,
            'monto_a_servicios': m_serv_guardado,
            'monto_a_renta': m_renta_guardado,
            'fue_reconstruido': False,
            'requiere_revision_manual': False,
            'motivo_revision': '',
        }

    # Recibo histórico previo a la política (posible backfill 0047 o 0/0/0): reconstruir orden 1° Mora, 2° Servicios, 3° Renta
    pagos_previos = CERO
    mora_ya_imputada_prev = CERO
    for r_prev in recibos_activos:
        if r_prev.id == recibo.id:
            break
        pagos_previos += cuantizar_dinero(r_prev.monto_pagado)
        mora_ya_imputada_prev += cuantizar_dinero(r_prev.monto_a_mora)

    # Verificar si hubo cargos de mora aplicados después de registrado el recibo
    reg_fecha = recibo.registrado_en.date() if recibo.registrado_en else recibo.fecha_pago
    mora_posterior_a_registro = any(
        cm.fecha_aplicacion and reg_fecha and cm.fecha_aplicacion > reg_fecha
        for cm in cargos_mora
    )
    if mora_posterior_a_registro:
        motivos.append("Existe cargo de mora aplicado después del registro del pago")

    if tiene_anulados:
        motivos.append("La factura tiene recibos anulados; verificar secuencia de abonos")

    mora_pend_antes = max(CERO, total_mora_fact - min(pagos_previos, total_mora_fact))
    rem1_antes = max(CERO, pagos_previos - total_mora_fact)
    serv_pend_antes = max(CERO, total_serv_fact - min(rem1_antes, total_serv_fact))
    rem2_antes = max(CERO, rem1_antes - total_serv_fact)
    renta_pend_antes = max(CERO, total_renta_fact - min(rem2_antes, total_renta_fact))

    p_mora = min(m_pagado, mora_pend_antes)
    p_rem1 = max(CERO, m_pagado - p_mora)
    p_serv = min(p_rem1, serv_pend_antes)
    p_rem2 = max(CERO, p_rem1 - p_serv)
    p_renta = min(p_rem2, renta_pend_antes)
    sobrante = max(CERO, p_rem2 - p_renta)
    if sobrante > CERO:
        p_renta += sobrante

    es_abono_parcial = m_pagado < (mora_pend_antes + serv_pend_antes + renta_pend_antes)
    if es_abono_parcial and len(recibos_activos) > 1:
        motivos.append("Abono parcial histórico reconstruido entre múltiples recibos")
    elif p_mora > CERO and p_mora < total_mora_fact:
        motivos.append("Abono parcial histórico que cubre solo parte de la mora")

    fue_reconstruido = (
        p_mora != m_mora_guardado
        or p_serv != m_serv_guardado
        or p_renta != m_renta_guardado
    )

    return {
        'monto_a_mora': p_mora,
        'monto_a_servicios': p_serv,
        'monto_a_renta': p_renta,
        'fue_reconstruido': fue_reconstruido,
        'requiere_revision_manual': bool(motivos),
        'motivo_revision': '; '.join(motivos),
    }


def _obtener_desglose_actual_recibo(recibo):
    m_pagado = cuantizar_dinero(recibo.monto_pagado)
    m_renta = cuantizar_dinero(recibo.monto_a_renta)
    m_serv = cuantizar_dinero(recibo.monto_a_servicios)
    m_mora = cuantizar_dinero(recibo.monto_a_mora)
    if m_renta == CERO and m_serv == CERO and m_mora == CERO and m_pagado > CERO:
        m_renta = m_pagado
    return {
        'renta': m_renta,
        'servicios': m_serv,
        'mora_total': m_mora,
        'mora_propietario': cuantizar_dinero(recibo.mora_para_propietario),
        'mora_agencia': cuantizar_dinero(recibo.mora_para_agencia),
        'politica': recibo.politica_mora_aplicada or '',
        'porcentaje_agencia': cuantizar_dinero(recibo.porcentaje_mora_agencia_aplicado),
    }


def _evaluar_periodo_propietario(propietario, mes, anio, liquidacion=None):
    """
    Evalúa en modo solo lectura los recibos y montos de liquidación para un propietario en mes/anio,
    comparando el estado actual vs el resultado con la política vigente del propietario/agencia.
    """
    propiedades = list(propietario.propiedades.filter(is_deleted=False))
    prop_ids = [p.id for p in propiedades]

    destino_vigente, pct_ag_vigente = propietario.obtener_politica_mora_efectiva()

    recibos = list(
        ReciboPago.objects.filter(
            factura__contrato__propiedad_id__in=prop_ids,
            fecha_pago__month=mes,
            fecha_pago__year=anio,
        ).select_related(
            'factura',
            'factura__contrato',
            'factura__contrato__propiedad',
            'factura__contrato__inquilino',
        ).prefetch_related(
            'factura__moras',
            'factura__recibos',
            'factura__detalles_servicios',
        ).order_by('fecha_pago', 'id')
    ) if prop_ids else []

    renta_actual = CERO
    servicios_actual = CERO
    mora_prop_actual = CERO
    mora_ag_actual = CERO

    renta_nueva = CERO
    servicios_nuevo = CERO
    mora_prop_nueva = CERO
    mora_ag_nueva = CERO
    mora_total_cobrada = CERO

    requiere_revision_manual = False
    motivos_revision = []
    recibos_detalle = []

    for r in recibos:
        if r.estado != 'ACTIVO':
            continue

        cur = _obtener_desglose_actual_recibo(r)
        renta_actual += cur['renta']
        servicios_actual += cur['servicios']
        mora_prop_actual += cur['mora_propietario']
        mora_ag_actual += cur['mora_agencia']

        imp = reconstruir_imputacion_recibo(r)
        m_prop_new, m_ag_new, pol_new, pct_new = calcular_reparto_mora_con_politica(
            imp['monto_a_mora'], destino_vigente, pct_ag_vigente
        )

        renta_nueva += imp['monto_a_renta']
        servicios_nuevo += imp['monto_a_servicios']
        mora_prop_nueva += m_prop_new
        mora_ag_nueva += m_ag_new
        mora_total_cobrada += imp['monto_a_mora']

        if imp['requiere_revision_manual']:
            requiere_revision_manual = True
            if imp['motivo_revision']:
                motivos_revision.append(f"Recibo #{r.id}: {imp['motivo_revision']}")

        cambia_recibo = (
            imp['monto_a_mora'] != cuantizar_dinero(r.monto_a_mora)
            or imp['monto_a_servicios'] != cuantizar_dinero(r.monto_a_servicios)
            or imp['monto_a_renta'] != cuantizar_dinero(r.monto_a_renta)
            or m_prop_new != cuantizar_dinero(r.mora_para_propietario)
            or m_ag_new != cuantizar_dinero(r.mora_para_agencia)
            or pol_new != (r.politica_mora_aplicada or '')
            or pct_new != cuantizar_dinero(r.porcentaje_mora_agencia_aplicado)
        )

        recibos_detalle.append({
            'recibo': r,
            'actual': cur,
            'nuevo': {
                'monto_a_mora': imp['monto_a_mora'],
                'monto_a_servicios': imp['monto_a_servicios'],
                'monto_a_renta': imp['monto_a_renta'],
                'mora_propietario': m_prop_new,
                'mora_agencia': m_ag_new,
                'politica': pol_new,
                'porcentaje_agencia': pct_new,
            },
            'fue_reconstruido': imp['fue_reconstruido'],
            'requiere_revision_manual': imp['requiere_revision_manual'],
            'motivo_revision': imp['motivo_revision'],
            'cambia': cambia_recibo,
        })

    # Gastos del período
    gastos_directos_list = list(
        MantenimientoUnidad.objects.filter(
            propiedad_id__in=prop_ids,
            fecha_reporte__month=mes,
            fecha_reporte__year=anio,
        )
    ) if prop_ids else []
    gastos_prop_calc = sum((cuantizar_dinero(m.costo) for m in gastos_directos_list), CERO)

    gastos_gen_list = list(
        GastoGeneralPropietario.objects.filter(
            Q(propietario_inmueble=propietario) | Q(propiedad_id__in=prop_ids),
            fecha__month=mes,
            fecha__year=anio,
        ).distinct()
    )
    gastos_gen_calc = sum((cuantizar_dinero(g.monto) for g in gastos_gen_list), CERO)

    gastos_impuestos_list = [g for g in gastos_gen_list if g.categoria in ('ITBIS_18', 'IMPUESTO_COMISION')]
    impuestos_registrados = sum((cuantizar_dinero(g.monto) for g in gastos_impuestos_list), CERO)

    # Comisión nueva sobre renta pura del propietario
    if propietario.tipo_comision == 'PORCENTAJE':
        factor = (propietario.porcentaje_comision or CERO) / Decimal('100.00')
        comision_nueva = (renta_nueva * factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        comision_actual_calc = (renta_actual * factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    else:
        comision_nueva = cuantizar_dinero(propietario.monto_comision_fijo) * len(propiedades)
        comision_actual_calc = comision_nueva

    ingresos_propietario_calc_actual = renta_actual + servicios_actual + mora_prop_actual
    ingresos_propietario_nuevo = renta_nueva + servicios_nuevo + mora_prop_nueva

    deducciones_nuevas = comision_nueva + gastos_prop_calc + gastos_gen_calc
    neto_nuevo = max(CERO, ingresos_propietario_nuevo - deducciones_nuevas)

    if liquidacion:
        rentas_cobradas_actual = cuantizar_dinero(liquidacion.monto_rentas_cobradas)
        comision_actual = cuantizar_dinero(liquidacion.monto_comision)
        gastos_prop_actual = cuantizar_dinero(liquidacion.monto_gastos_propiedades)
        gastos_gen_actual = cuantizar_dinero(liquidacion.monto_gastos_generales)
        neto_actual = cuantizar_dinero(liquidacion.monto_neto_pagado)
    else:
        rentas_cobradas_actual = ingresos_propietario_calc_actual
        comision_actual = comision_actual_calc
        gastos_prop_actual = gastos_prop_calc
        gastos_gen_actual = gastos_gen_calc
        neto_actual = max(CERO, ingresos_propietario_calc_actual - (comision_actual + gastos_prop_actual + gastos_gen_actual))

    itbis_sugerido_actual = (comision_actual * Decimal('0.18')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    itbis_sugerido_nuevo = (comision_nueva * Decimal('0.18')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    cambia_liquidacion = (
        rentas_cobradas_actual != ingresos_propietario_nuevo
        or comision_actual != comision_nueva
        or gastos_prop_actual != gastos_prop_calc
        or gastos_gen_actual != gastos_gen_calc
        or neto_actual != neto_nuevo
    )
    cambia_algun_recibo = any(item['cambia'] for item in recibos_detalle)

    estado_cuenta_previo = RegistroEstadoCuentaLiquidacion.objects.filter(
        propietario_inmueble=propietario,
        periodo_mes=mes,
        periodo_anio=anio,
    ).exists()

    return {
        'propietario': propietario,
        'liquidacion': liquidacion,
        'mes': mes,
        'anio': anio,
        'politica_vigente': destino_vigente,
        'porcentaje_agencia_vigente': pct_ag_vigente,
        'recibos_detalle': recibos_detalle,
        'cantidad_recibos_activos': len(recibos_detalle),
        'cantidad_reconstruidos': sum(1 for item in recibos_detalle if item['fue_reconstruido']),
        'requiere_revision_manual': requiere_revision_manual,
        'motivos_revision': motivos_revision,
        'estado_cuenta_previo': estado_cuenta_previo,
        'sin_cambios': (not cambia_liquidacion) and (not cambia_algun_recibo),
        # Valores actuales
        'rentas_cobradas_actual': rentas_cobradas_actual,
        'renta_pura_actual': renta_actual,
        'servicios_actual': servicios_actual,
        'mora_propietario_actual': mora_prop_actual,
        'mora_agencia_actual': mora_ag_actual,
        'comision_actual': comision_actual,
        'gastos_propiedades_actual': gastos_prop_actual,
        'gastos_generales_actual': gastos_gen_actual,
        'impuestos_registrados': impuestos_registrados,
        'base_itbis_actual': comision_actual,
        'itbis_sugerido_actual': itbis_sugerido_actual,
        'neto_actual': neto_actual,
        # Valores nuevos
        'rentas_cobradas_nuevo': ingresos_propietario_nuevo,
        'renta_pura_nueva': renta_nueva,
        'servicios_nuevo': servicios_nuevo,
        'mora_propietario_nueva': mora_prop_nueva,
        'mora_agencia_nueva': mora_ag_nueva,
        'mora_total_cobrada': mora_total_cobrada,
        'comision_nueva': comision_nueva,
        'gastos_propiedades_nuevo': gastos_prop_calc,
        'gastos_generales_nuevo': gastos_gen_calc,
        'base_itbis_nueva': comision_nueva,
        'itbis_sugerido_nuevo': itbis_sugerido_nuevo,
        'neto_nuevo': neto_nuevo,
        # Diferencias
        'mora_pasa_a_agencia': mora_ag_nueva - mora_ag_actual,
        'diferencia_comision': comision_nueva - comision_actual,
        'diferencia_itbis_sugerido': itbis_sugerido_nuevo - itbis_sugerido_actual,
        'diferencia_neto': neto_nuevo - neto_actual,
    }


def _acumular_en_resumen_propietario(resumen_por_propietario, evaluacion):
    prop = evaluacion['propietario']
    prop_id = prop.id
    if prop_id not in resumen_por_propietario:
        resumen_por_propietario[prop_id] = {
            'propietario': prop,
            'politica_vigente': evaluacion['politica_vigente'],
            'porcentaje_agencia': evaluacion['porcentaje_agencia_vigente'],
            'cantidad_liquidaciones': 0,
            'cantidad_con_cambios': 0,
            'cantidad_revision_manual': 0,
            'rentas_actual': CERO,
            'rentas_nuevo': CERO,
            'comision_actual': CERO,
            'comision_nuevo': CERO,
            'impuestos_registrados': CERO,
            'itbis_sugerido_actual': CERO,
            'itbis_sugerido_nuevo': CERO,
            'mora_pasa_a_agencia': CERO,
            'neto_actual': CERO,
            'neto_nuevo': CERO,
            'diferencia_neto': CERO,
            'liquidacion_ids': [],
        }

    rp = resumen_por_propietario[prop_id]
    rp['cantidad_liquidaciones'] += 1
    if not evaluacion['sin_cambios']:
        rp['cantidad_con_cambios'] += 1
    if evaluacion['requiere_revision_manual']:
        rp['cantidad_revision_manual'] += 1
    rp['rentas_actual'] += evaluacion['rentas_cobradas_actual']
    rp['rentas_nuevo'] += evaluacion['rentas_cobradas_nuevo']
    rp['comision_actual'] += evaluacion['comision_actual']
    rp['comision_nuevo'] += evaluacion['comision_nueva']
    rp['impuestos_registrados'] += evaluacion['impuestos_registrados']
    rp['itbis_sugerido_actual'] += evaluacion['itbis_sugerido_actual']
    rp['itbis_sugerido_nuevo'] += evaluacion['itbis_sugerido_nuevo']
    rp['mora_pasa_a_agencia'] += evaluacion['mora_pasa_a_agencia']
    rp['neto_actual'] += evaluacion['neto_actual']
    rp['neto_nuevo'] += evaluacion['neto_nuevo']
    rp['diferencia_neto'] += evaluacion['diferencia_neto']
    if evaluacion['liquidacion']:
        rp['liquidacion_ids'].append(evaluacion['liquidacion'].id)


def simular_recalculo_liquidaciones(portafolio, desde_anio, desde_mes, hasta_anio, hasta_mes, propietario_id=None):
    """
    Simula en modo estrictamente de solo lectura el recálculo de liquidaciones pendientes
    (tanto borradores PENDIENTE como períodos con cobros aún sin borrador guardado)
    para un portafolio y rango de meses (opcionalmente filtrado por un propietario).
    """
    meses_lista = generar_meses_rango(desde_anio, desde_mes, hasta_anio, hasta_mes)
    meses_set = set(meses_lista)

    propietarios_qs = PropietarioInmueble.objects.filter(portafolio=portafolio).order_by('nombre')
    if propietario_id:
        propietarios_qs = propietarios_qs.filter(id=propietario_id)

    propietarios_map = {p.id: p for p in propietarios_qs}

    liqs_qs = LiquidacionPropietario.objects.filter(
        propietario_inmueble__in=propietarios_qs,
    ).select_related('propietario_inmueble').order_by('propietario_inmueble__nombre', 'periodo_anio', 'periodo_mes')

    filas_elegibles = []
    filas_excluidas = []
    resumen_por_propietario = {}

    for liq in liqs_qs:
        if (liq.periodo_anio, liq.periodo_mes) not in meses_set:
            continue

        if es_liquidacion_pagada(liq):
            filas_excluidas.append({
                'liquidacion': liq,
                'propietario': liq.propietario_inmueble,
                'mes': liq.periodo_mes,
                'anio': liq.periodo_anio,
                'estado': liq.estado,
                'fecha_pago': liq.fecha_pago,
                'referencia_transaccion': liq.referencia_transaccion or '',
                'tiene_comprobante': bool(liq.comprobante_pago and getattr(liq.comprobante_pago, 'name', '')),
                'neto_pagado': cuantizar_dinero(liq.monto_neto_pagado),
                'motivo_exclusion': motivo_exclusion_liquidacion(liq),
            })
            continue

        evaluacion = _evaluar_periodo_propietario(
            liq.propietario_inmueble,
            liq.periodo_mes,
            liq.periodo_anio,
            liquidacion=liq,
        )
        filas_elegibles.append(evaluacion)
        _acumular_en_resumen_propietario(resumen_por_propietario, evaluacion)

    # Incluir también períodos pendientes que tienen cobros activos pero aún no tienen fila en LiquidacionPropietario
    liqs_existentes_keys = {
        (l.propietario_inmueble_id, l.periodo_anio, l.periodo_mes)
        for l in liqs_qs
        if (l.periodo_anio, l.periodo_mes) in meses_set
    }
    periodos_sin_liquidacion = []
    for prop_id, prop_obj in propietarios_map.items():
        for anio_i, mes_i in meses_lista:
            if (prop_id, anio_i, mes_i) in liqs_existentes_keys:
                continue
            has_recibos = ReciboPago.objects.filter(
                factura__contrato__propiedad__propietario_inmueble_id=prop_id,
                fecha_pago__year=anio_i,
                fecha_pago__month=mes_i,
                estado='ACTIVO',
            ).exists()
            if has_recibos:
                ev_sin = _evaluar_periodo_propietario(prop_obj, mes_i, anio_i, liquidacion=None)
                if (
                    ev_sin['mora_total_cobrada'] > CERO
                    or ev_sin['mora_pasa_a_agencia'] != CERO
                    or not ev_sin['sin_cambios']
                    or propietario_id is not None
                ):
                    filas_elegibles.append(ev_sin)
                    _acumular_en_resumen_propietario(resumen_por_propietario, ev_sin)
                    if ev_sin['mora_total_cobrada'] > CERO or ev_sin['mora_pasa_a_agencia'] != CERO:
                        periodos_sin_liquidacion.append(ev_sin)

    periodos_disponibles_propietario = []
    if propietario_id:
        periodos_raw = (
            ReciboPago.objects.filter(
                factura__contrato__propiedad__propietario_inmueble_id=propietario_id,
                estado='ACTIVO',
            )
            .values_list('fecha_pago__year', 'fecha_pago__month')
            .distinct()
            .order_by('-fecha_pago__year', '-fecha_pago__month')
        )
        periodos_disponibles_propietario = [(y, m) for y, m in periodos_raw if y and m][:12]

    totales = {
        'elegibles_total': len(filas_elegibles),
        'elegibles_con_cambios': sum(1 for f in filas_elegibles if not f['sin_cambios']),
        'excluidas_pagadas': len(filas_excluidas),
        'revision_manual': sum(1 for f in filas_elegibles if f['requiere_revision_manual']),
        'mora_pasa_a_agencia': sum((f['mora_pasa_a_agencia'] for f in filas_elegibles), CERO),
        'neto_actual': sum((f['neto_actual'] for f in filas_elegibles), CERO),
        'neto_nuevo': sum((f['neto_nuevo'] for f in filas_elegibles), CERO),
        'diferencia_neto': sum((f['diferencia_neto'] for f in filas_elegibles), CERO),
        'comision_actual': sum((f['comision_actual'] for f in filas_elegibles), CERO),
        'comision_nueva': sum((f['comision_nueva'] for f in filas_elegibles), CERO),
        'itbis_sugerido_actual': sum((f['itbis_sugerido_actual'] for f in filas_elegibles), CERO),
        'itbis_sugerido_nuevo': sum((f['itbis_sugerido_nuevo'] for f in filas_elegibles), CERO),
    }

    return {
        'portafolio': portafolio,
        'desde_anio': int(desde_anio),
        'desde_mes': int(desde_mes),
        'hasta_anio': int(hasta_anio),
        'hasta_mes': int(hasta_mes),
        'meses': meses_lista,
        'filas_elegibles': filas_elegibles,
        'filas_excluidas': filas_excluidas,
        'resumen_por_propietario': list(resumen_por_propietario.values()),
        'periodos_sin_liquidacion': periodos_sin_liquidacion,
        'periodos_disponibles_propietario': periodos_disponibles_propietario,
        'totales': totales,
    }


def aplicar_recalculo_propietario(
    portafolio_id,
    propietario_id,
    desde_anio,
    desde_mes,
    hasta_anio,
    hasta_mes,
    motivo,
    usuario,
    liquidacion_ids=None,
    incluir_sin_borrador=True,
):
    """
    Aplica el recálculo de mora y liquidaciones pendientes de pago para UN propietario
    dentro de `transaction.atomic()` con bloqueo `select_for_update()`.
    - Rechaza inmediatamente si alguna liquidación seleccionada ya está pagada o tiene transferencia.
    - Garantiza idempotencia: si no hay cambios, no modifica registros ni duplica historial.
    - Conserva los montos de pago originales (`monto_pagado`) y los recibos del inquilino.
    """
    motivo_limpio = (motivo or '').strip()
    if len(motivo_limpio) < 3:
        raise ErrorRecalculoLiquidacion(
            "Debes indicar un motivo claro antes de confirmar el recálculo.",
            codigo='MOTIVO_REQUERIDO',
        )

    meses_set = set(generar_meses_rango(desde_anio, desde_mes, hasta_anio, hasta_mes))

    with transaction.atomic():
        portafolio = Portafolio.objects.select_for_update().get(id=portafolio_id)
        propietario = PropietarioInmueble.objects.select_for_update().get(
            id=propietario_id,
            portafolio=portafolio,
        )

        liqs_qs = LiquidacionPropietario.objects.select_for_update().filter(
            propietario_inmueble=propietario,
        ).order_by('periodo_anio', 'periodo_mes', 'id')

        if liquidacion_ids:
            liqs_qs = liqs_qs.filter(id__in=liquidacion_ids)

        liqs_objetivo = []
        periodos_con_liq = set()
        excluidas_en_rango = 0
        for liq in liqs_qs:
            if not liquidacion_ids and (liq.periodo_anio, liq.periodo_mes) not in meses_set:
                continue
            periodos_con_liq.add((liq.periodo_anio, liq.periodo_mes))
            if es_liquidacion_pagada(liq):
                if liquidacion_ids:
                    raise ErrorRecalculoLiquidacion(MENSAJE_LIQUIDACION_PAGADA, codigo='LIQUIDACION_PAGADA')
                excluidas_en_rango += 1
                continue
            liqs_objetivo.append(liq)

        propiedades = propietario.propiedades.filter(is_deleted=False)
        prop_ids = list(propiedades.values_list('id', flat=True))

        # Si hay meses en el rango con recibos activos aún sin borrador guardado, preparar borrador PENDIENTE con valores anteriores
        sin_cambios_sin_borrador = []
        if incluir_sin_borrador and prop_ids:
            for anio_i, mes_i in sorted(meses_set):
                if (anio_i, mes_i) in periodos_con_liq:
                    continue
                recibos_mes_qs = ReciboPago.objects.select_for_update().filter(
                    factura__contrato__propiedad_id__in=prop_ids,
                    fecha_pago__month=mes_i,
                    fecha_pago__year=anio_i,
                ).order_by('id')
                if not recibos_mes_qs.filter(estado='ACTIVO').exists():
                    continue
                ev_prev = _evaluar_periodo_propietario(propietario, mes_i, anio_i, liquidacion=None)
                if ev_prev['sin_cambios']:
                    sin_cambios_sin_borrador.append((anio_i, mes_i))
                    continue
                liq_creada = LiquidacionPropietario.objects.create(
                    propietario_inmueble=propietario,
                    periodo_mes=mes_i,
                    periodo_anio=anio_i,
                    monto_rentas_cobradas=ev_prev['rentas_cobradas_actual'],
                    monto_comision=ev_prev['comision_actual'],
                    monto_gastos_propiedades=ev_prev['gastos_propiedades_actual'],
                    monto_gastos_generales=ev_prev['gastos_generales_actual'],
                    monto_neto_pagado=ev_prev['neto_actual'],
                    estado='PENDIENTE',
                    registrado_por=usuario,
                )
                liqs_objetivo.append(liq_creada)

        if not liqs_objetivo:
            if sin_cambios_sin_borrador:
                return {
                    'recalculadas': [],
                    'sin_cambios': [],
                    'propietario': propietario,
                    'portafolio': portafolio,
                }
            if excluidas_en_rango > 0:
                raise ErrorRecalculoLiquidacion(MENSAJE_LIQUIDACION_PAGADA, codigo='LIQUIDACION_PAGADA')
            raise ErrorRecalculoLiquidacion(
                "No se encontraron liquidaciones pendientes de pago para este propietario en el rango seleccionado.",
                codigo='SIN_LIQUIDACIONES_PENDIENTES',
            )

        recalculadas = []
        sin_cambios = []

        for liq in liqs_objetivo:
            # Bloquear recibos del período en orden determinístico antes de evaluar y actualizar
            if prop_ids:
                list(
                    ReciboPago.objects.select_for_update().filter(
                        factura__contrato__propiedad_id__in=prop_ids,
                        fecha_pago__month=liq.periodo_mes,
                        fecha_pago__year=liq.periodo_anio,
                    ).order_by('id')
                )

            evaluacion = _evaluar_periodo_propietario(
                propietario,
                liq.periodo_mes,
                liq.periodo_anio,
                liquidacion=liq,
            )

            if evaluacion['sin_cambios']:
                sin_cambios.append(liq)
                continue

            ultimo_ver = (
                HistorialLiquidacionPropietario.objects.filter(liquidacion=liq)
                .aggregate(mx=Max('numero_version'))['mx']
                or 0
            )
            nueva_version = ultimo_ver + 1

            estado_cuenta_previo = RegistroEstadoCuentaLiquidacion.objects.filter(
                propietario_inmueble=propietario,
                periodo_mes=liq.periodo_mes,
                periodo_anio=liq.periodo_anio,
            ).exists()

            # 2.a Guardar copia de la versión anterior en tabla de historial
            historial = HistorialLiquidacionPropietario.objects.create(
                liquidacion=liq,
                portafolio=portafolio,
                propietario_inmueble=propietario,
                periodo_mes=liq.periodo_mes,
                periodo_anio=liq.periodo_anio,
                numero_version=nueva_version,
                tipo_evento='RECALCULO',
                monto_rentas_cobradas_anterior=liq.monto_rentas_cobradas,
                monto_comision_anterior=liq.monto_comision,
                monto_gastos_propiedades_anterior=liq.monto_gastos_propiedades,
                monto_gastos_generales_anterior=liq.monto_gastos_generales,
                monto_neto_pagado_anterior=liq.monto_neto_pagado,
                estado_anterior=liq.estado,
                notas_anterior=liq.notas,
                fecha_liquidacion_anterior=liq.creado_en,
                monto_rentas_cobradas_nuevo=evaluacion['rentas_cobradas_nuevo'],
                monto_comision_nuevo=evaluacion['comision_nueva'],
                monto_gastos_propiedades_nuevo=evaluacion['gastos_propiedades_nuevo'],
                monto_gastos_generales_nuevo=evaluacion['gastos_generales_nuevo'],
                monto_neto_pagado_nuevo=evaluacion['neto_nuevo'],
                mora_propietario_anterior=evaluacion['mora_propietario_actual'],
                mora_propietario_nuevo=evaluacion['mora_propietario_nueva'],
                mora_agencia_anterior=evaluacion['mora_agencia_actual'],
                mora_agencia_nuevo=evaluacion['mora_agencia_nueva'],
                politica_aplicada=evaluacion['politica_vigente'],
                porcentaje_agencia_aplicado=evaluacion['porcentaje_agencia_vigente'],
                motivo=motivo_limpio,
                usuario=usuario,
                estado_cuenta_previo_emitido=estado_cuenta_previo,
                etiqueta_version='versión recalculada' if estado_cuenta_previo else '',
                mostrar_marca_al_propietario=False,
            )

            # 2.b Reclasificar la porción de mora de los recibos del período (sin alterar monto_pagado)
            detalles_recibos_audit = []
            for item in evaluacion['recibos_detalle']:
                r = item['recibo']
                act = item['actual']
                nvo = item['nuevo']

                HistorialMoraReciboPago.objects.create(
                    historial_liquidacion=historial,
                    recibo=r,
                    recibo_id_referencia=r.id,
                    monto_a_mora_anterior=r.monto_a_mora,
                    monto_a_servicios_anterior=r.monto_a_servicios,
                    monto_a_renta_anterior=r.monto_a_renta,
                    monto_mora_propietario_anterior=r.monto_mora_propietario,
                    monto_mora_agencia_anterior=r.monto_mora_agencia,
                    politica_mora_aplicada_anterior=r.politica_mora_aplicada or '',
                    porcentaje_mora_agencia_anterior=r.porcentaje_mora_agencia_aplicado or CERO,
                    monto_a_mora_nuevo=nvo['monto_a_mora'],
                    monto_a_servicios_nuevo=nvo['monto_a_servicios'],
                    monto_a_renta_nuevo=nvo['monto_a_renta'],
                    monto_mora_propietario_nuevo=nvo['mora_propietario'],
                    monto_mora_agencia_nuevo=nvo['mora_agencia'],
                    politica_mora_aplicada_nuevo=nvo['politica'],
                    porcentaje_mora_agencia_nuevo=nvo['porcentaje_agencia'],
                    fue_reconstruido=item['fue_reconstruido'],
                    requiere_revision_manual=item['requiere_revision_manual'],
                    motivo_revision=item['motivo_revision'],
                )

                if item['cambia']:
                    ReciboPago.objects.filter(pk=r.pk).update(
                        monto_a_mora=nvo['monto_a_mora'],
                        monto_a_servicios=nvo['monto_a_servicios'],
                        monto_a_renta=nvo['monto_a_renta'],
                        monto_mora_propietario=nvo['mora_propietario'],
                        monto_mora_agencia=nvo['mora_agencia'],
                        politica_mora_aplicada=nvo['politica'],
                        porcentaje_mora_agencia_aplicado=nvo['porcentaje_agencia'],
                    )
                    detalles_recibos_audit.append(
                        f"Recibo #{r.id} (Mora prop: {act['mora_propietario']:.2f}->{nvo['mora_propietario']:.2f}, "
                        f"Mora ag: {act['mora_agencia']:.2f}->{nvo['mora_agencia']:.2f})"
                    )

            # 2.c Recalcular liquidación usando la misma lógica oficial de liquidacion_service
            resumen = calcular_resumen_liquidacion_periodo(
                propiedades,
                liq.periodo_mes,
                liq.periodo_anio,
                propietario=propietario,
            )

            neto_anterior = liq.monto_neto_pagado
            rentas_anterior = liq.monto_rentas_cobradas
            comision_anterior = liq.monto_comision

            liq.monto_rentas_cobradas = resumen['total_ingresos_propietario']
            liq.monto_comision = resumen['monto_comision']
            liq.monto_gastos_propiedades = resumen['total_gastos_propiedades']
            liq.monto_gastos_generales = resumen['total_gastos_generales']
            liq.monto_neto_pagado = resumen['neto_a_liquidar_mes']
            liq.registrado_por = usuario
            liq.save(update_fields=[
                'monto_rentas_cobradas',
                'monto_comision',
                'monto_gastos_propiedades',
                'monto_gastos_generales',
                'monto_neto_pagado',
                'registrado_por',
            ])

            # Sincronizar montos nuevos en historial por si hubo ajuste exacto
            if (
                historial.monto_rentas_cobradas_nuevo != liq.monto_rentas_cobradas
                or historial.monto_comision_nuevo != liq.monto_comision
                or historial.monto_neto_pagado_nuevo != liq.monto_neto_pagado
            ):
                historial.monto_rentas_cobradas_nuevo = liq.monto_rentas_cobradas
                historial.monto_comision_nuevo = liq.monto_comision
                historial.monto_gastos_propiedades_nuevo = liq.monto_gastos_propiedades
                historial.monto_gastos_generales_nuevo = liq.monto_gastos_generales
                historial.monto_neto_pagado_nuevo = liq.monto_neto_pagado
                historial.save(update_fields=[
                    'monto_rentas_cobradas_nuevo',
                    'monto_comision_nuevo',
                    'monto_gastos_propiedades_nuevo',
                    'monto_gastos_generales_nuevo',
                    'monto_neto_pagado_nuevo',
                ])

            resumen_recibos_txt = "; ".join(detalles_recibos_audit) if detalles_recibos_audit else "Sin cambios en recibos individuales"
            marca_txt = " [versión recalculada]" if estado_cuenta_previo else ""
            AuditLog.objects.create(
                accion='EDITAR',
                modulo='LiquidacionPropietario',
                descripcion=(
                    f"Recálculo de liquidación #{liq.id} ({propietario.nombre} {liq.periodo_mes:02d}/{liq.periodo_anio}){marca_txt}. "
                    f"Política: {evaluacion['politica_vigente']} ({evaluacion['porcentaje_agencia_vigente']:.2f}% agencia). "
                    f"Rentas: RD$ {rentas_anterior:,.2f} -> RD$ {liq.monto_rentas_cobradas:,.2f}. "
                    f"Comisión: RD$ {comision_anterior:,.2f} -> RD$ {liq.monto_comision:,.2f}. "
                    f"Neto: RD$ {neto_anterior:,.2f} -> RD$ {liq.monto_neto_pagado:,.2f}. "
                    f"Mora agencia: RD$ {evaluacion['mora_agencia_actual']:,.2f} -> RD$ {evaluacion['mora_agencia_nueva']:,.2f}. "
                    f"Motivo: {motivo_limpio}. Recibos: {resumen_recibos_txt}."
                ),
                usuario=usuario,
                portafolio=portafolio,
            )
            recalculadas.append((liq, historial))

    return {
        'recalculadas': recalculadas,
        'sin_cambios': sin_cambios,
        'propietario': propietario,
        'portafolio': portafolio,
    }


def revertir_recalculo_liquidacion(historial_id, motivo, usuario, portafolios_permitidos=None):
    """
    Restaura exactamente la versión anterior de una liquidación y la clasificación de mora
    de sus recibos asociados dentro de `transaction.atomic()` con bloqueo `select_for_update()`.
    Solo permitido mientras la liquidación siga sin pagar y sin transferencia registrada.
    """
    motivo_limpio = (motivo or '').strip()
    if len(motivo_limpio) < 3:
        raise ErrorRecalculoLiquidacion(
            "Debes indicar un motivo obligatorio para revertir el recálculo.",
            codigo='MOTIVO_REQUERIDO',
        )

    with transaction.atomic():
        qs_hist = HistorialLiquidacionPropietario.objects.select_for_update()
        if portafolios_permitidos is not None:
            qs_hist = qs_hist.filter(portafolio__in=portafolios_permitidos)

        historial = qs_hist.get(id=historial_id)

        if historial.tipo_evento != 'RECALCULO':
            raise ErrorRecalculoLiquidacion(
                "Solo se pueden revertir registros de recálculo.",
                codigo='EVENTO_INVALIDO',
            )

        if historial.revertida:
            raise ErrorRecalculoLiquidacion(
                "Este recálculo ya fue revertido anteriormente.",
                codigo='YA_REVERTIDA',
            )

        liq = LiquidacionPropietario.objects.select_for_update().get(id=historial.liquidacion_id)
        if es_liquidacion_pagada(liq):
            raise ErrorRecalculoLiquidacion(
                "Esta liquidación ya fue pagada al propietario y no se puede revertir.",
                codigo='LIQUIDACION_PAGADA',
            )

        # Exigir revertir en orden LIFO si hubiera múltiples recálculos activos
        hay_posterior = HistorialLiquidacionPropietario.objects.filter(
            liquidacion=liq,
            tipo_evento='RECALCULO',
            revertida=False,
            numero_version__gt=historial.numero_version,
        ).exists()
        if hay_posterior:
            raise ErrorRecalculoLiquidacion(
                "Existe un recálculo más reciente para esta liquidación. Debes revertir primero la última versión.",
                codigo='VERSION_NO_ES_ULTIMA',
            )

        items_recibos = list(
            historial.recibos_afectados.select_related('recibo').order_by('recibo_id_referencia')
        )
        recibo_ids = [it.recibo_id for it in items_recibos if it.recibo_id]
        if recibo_ids:
            list(ReciboPago.objects.select_for_update().filter(id__in=recibo_ids).order_by('id'))

        # Guardar valores actuales antes de restaurar (para registrar evento de reversión)
        rentas_antes_reversion = liq.monto_rentas_cobradas
        comision_antes_reversion = liq.monto_comision
        g_prop_antes_reversion = liq.monto_gastos_propiedades
        g_gen_antes_reversion = liq.monto_gastos_generales
        neto_antes_reversion = liq.monto_neto_pagado
        estado_antes_reversion = liq.estado
        notas_antes_reversion = liq.notas

        # Restaurar recibos exactos (si siguen activos; los anulados no se reactivan)
        recibos_restaurados_txt = []
        for it in items_recibos:
            if not it.recibo_id:
                continue
            r_actual = ReciboPago.objects.filter(id=it.recibo_id).first()
            if not r_actual or r_actual.estado != 'ACTIVO':
                continue
            ReciboPago.objects.filter(pk=it.recibo_id, estado='ACTIVO').update(
                monto_a_mora=it.monto_a_mora_anterior,
                monto_a_servicios=it.monto_a_servicios_anterior,
                monto_a_renta=it.monto_a_renta_anterior,
                monto_mora_propietario=it.monto_mora_propietario_anterior,
                monto_mora_agencia=it.monto_mora_agencia_anterior,
                politica_mora_aplicada=it.politica_mora_aplicada_anterior,
                porcentaje_mora_agencia_aplicado=it.porcentaje_mora_agencia_anterior,
            )
            recibos_restaurados_txt.append(
                f"Recibo #{it.recibo_id} (Mora prop: {it.monto_mora_propietario_anterior:.2f}, "
                f"Mora ag: {it.monto_mora_agencia_anterior:.2f})"
            )

        # Restaurar liquidación exacta
        liq.monto_rentas_cobradas = historial.monto_rentas_cobradas_anterior
        liq.monto_comision = historial.monto_comision_anterior
        liq.monto_gastos_propiedades = historial.monto_gastos_propiedades_anterior
        liq.monto_gastos_generales = historial.monto_gastos_generales_anterior
        liq.monto_neto_pagado = historial.monto_neto_pagado_anterior
        liq.estado = historial.estado_anterior
        liq.notas = historial.notas_anterior
        liq.registrado_por = usuario
        liq.save(update_fields=[
            'monto_rentas_cobradas',
            'monto_comision',
            'monto_gastos_propiedades',
            'monto_gastos_generales',
            'monto_neto_pagado',
            'estado',
            'notas',
            'registrado_por',
        ])

        ahora = timezone.now()
        historial.revertida = True
        historial.revertida_en = ahora
        historial.revertida_por = usuario
        historial.motivo_reversion = motivo_limpio
        historial.save(update_fields=[
            'revertida',
            'revertida_en',
            'revertida_por',
            'motivo_reversion',
        ])

        ultimo_ver = (
            HistorialLiquidacionPropietario.objects.filter(liquidacion=liq)
            .aggregate(mx=Max('numero_version'))['mx']
            or 0
        )
        evento_reversion = HistorialLiquidacionPropietario.objects.create(
            liquidacion=liq,
            portafolio=historial.portafolio,
            propietario_inmueble=historial.propietario_inmueble,
            periodo_mes=liq.periodo_mes,
            periodo_anio=liq.periodo_anio,
            numero_version=ultimo_ver + 1,
            tipo_evento='REVERSION',
            monto_rentas_cobradas_anterior=rentas_antes_reversion,
            monto_comision_anterior=comision_antes_reversion,
            monto_gastos_propiedades_anterior=g_prop_antes_reversion,
            monto_gastos_generales_anterior=g_gen_antes_reversion,
            monto_neto_pagado_anterior=neto_antes_reversion,
            estado_anterior=estado_antes_reversion,
            notas_anterior=notas_antes_reversion,
            fecha_liquidacion_anterior=historial.creado_en,
            monto_rentas_cobradas_nuevo=liq.monto_rentas_cobradas,
            monto_comision_nuevo=liq.monto_comision,
            monto_gastos_propiedades_nuevo=liq.monto_gastos_propiedades,
            monto_gastos_generales_nuevo=liq.monto_gastos_generales,
            monto_neto_pagado_nuevo=liq.monto_neto_pagado,
            mora_propietario_anterior=historial.mora_propietario_nuevo,
            mora_propietario_nuevo=historial.mora_propietario_anterior,
            mora_agencia_anterior=historial.mora_agencia_nuevo,
            mora_agencia_nuevo=historial.mora_agencia_anterior,
            politica_aplicada=historial.politica_aplicada,
            porcentaje_agencia_aplicado=historial.porcentaje_agencia_aplicado,
            motivo=motivo_limpio,
            usuario=usuario,
        )

        AuditLog.objects.create(
            accion='EDITAR',
            modulo='LiquidacionPropietario',
            descripcion=(
                f"Reversión de recálculo v{historial.numero_version} en liquidación #{liq.id} "
                f"({historial.propietario_inmueble.nombre} {liq.periodo_mes:02d}/{liq.periodo_anio}). "
                f"Neto restaurado: RD$ {neto_antes_reversion:,.2f} -> RD$ {liq.monto_neto_pagado:,.2f}. "
                f"Motivo: {motivo_limpio}. Recibos restaurados: {', '.join(recibos_restaurados_txt) or 'Ninguno'}."
            ),
            usuario=usuario,
            portafolio=historial.portafolio,
        )

    return {
        'liquidacion': liq,
        'historial_revertido': historial,
        'evento_reversion': evento_reversion,
    }
