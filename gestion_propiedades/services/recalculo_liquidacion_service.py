from decimal import Decimal, ROUND_HALF_UP
from django.db.models import Q
from ..models import (
    Portafolio,
    PropietarioInmueble,
    Propiedad,
    ReciboPago,
    MantenimientoUnidad,
    GastoGeneralPropietario,
    LiquidacionPropietario,
    HistorialLiquidacionPropietario,
    RegistroEstadoCuentaLiquidacion,
)

CERO = Decimal('0.00')
MENSAJE_LIQUIDACION_PAGADA = "Esta liquidación ya fue pagada al propietario y no se puede recalcular"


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

    itbis_sugerido_actual = (renta_actual * Decimal('0.18')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    itbis_sugerido_nuevo = (renta_nueva * Decimal('0.18')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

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
        'base_itbis_actual': renta_actual,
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
        'base_itbis_nueva': renta_nueva,
        'itbis_sugerido_nuevo': itbis_sugerido_nuevo,
        'neto_nuevo': neto_nuevo,
        # Diferencias
        'mora_pasa_a_agencia': mora_ag_nueva - mora_ag_actual,
        'diferencia_comision': comision_nueva - comision_actual,
        'diferencia_itbis_sugerido': itbis_sugerido_nuevo - itbis_sugerido_actual,
        'diferencia_neto': neto_nuevo - neto_actual,
    }


def simular_recalculo_liquidaciones(portafolio, desde_anio, desde_mes, hasta_anio, hasta_mes, propietario_id=None):
    """
    Simula en modo estrictamente de solo lectura el recálculo de liquidaciones pendientes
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

        prop_id = liq.propietario_inmueble_id
        if prop_id not in resumen_por_propietario:
            resumen_por_propietario[prop_id] = {
                'propietario': liq.propietario_inmueble,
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
        rp['liquidacion_ids'].append(liq.id)

    # Detectar si hay meses en el rango con cobros con mora pero sin borrador de liquidación creado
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
                if ev_sin['mora_total_cobrada'] > CERO or ev_sin['mora_pasa_a_agencia'] != CERO:
                    periodos_sin_liquidacion.append(ev_sin)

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
        'totales': totales,
    }
