from datetime import datetime
from django.core.management.base import BaseCommand, CommandError
from gestion_propiedades.models import Portafolio, PropietarioInmueble
from gestion_propiedades.services.recalculo_liquidacion_service import simular_recalculo_liquidaciones
from gestion_propiedades.utils_excel import (
    generar_csv_simulacion_liquidaciones,
    generar_excel_simulacion_liquidaciones,
)


def _parsear_mes_anio(valor, nombre_flag):
    val = (valor or '').strip()
    for fmt in ('%Y-%m-%d', '%Y-%m'):
        try:
            dt = datetime.strptime(val, fmt)
            return dt.year, dt.month
        except ValueError:
            continue
    raise CommandError(f'El parámetro {nombre_flag} debe tener formato YYYY-MM o YYYY-MM-DD (recibido: {valor!r}).')


class Command(BaseCommand):
    help = (
        'Simula en modo solo lectura el recálculo de liquidaciones pendientes según la política '
        'de mora vigente de la agencia/propietario, mostrando diferencias y liquidaciones excluidas.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--agencia', type=str, required=False, help='ID numérico o nombre parcial de la agencia.')
        parser.add_argument('--portafolio-id', type=int, required=False, help='ID del portafolio.')
        parser.add_argument('--desde', type=str, required=True, help='Mes/fecha inicial (YYYY-MM o YYYY-MM-DD).')
        parser.add_argument('--hasta', type=str, required=True, help='Mes/fecha final (YYYY-MM o YYYY-MM-DD).')
        parser.add_argument('--propietario-id', type=int, required=False, help='ID opcional de un propietario específico.')
        parser.add_argument(
            '--formato',
            type=str,
            default='tabla',
            choices=['tabla', 'csv', 'xlsx'],
            help='Formato de salida: tabla (consola), csv o xlsx.',
        )
        parser.add_argument(
            '--salida',
            type=str,
            required=False,
            help='Ruta de archivo de salida (recomendado para --formato csv o xlsx).',
        )

    def handle(self, *args, **options):
        portafolio = self._resolver_portafolio(options.get('agencia'), options.get('portafolio_id'))
        desde_anio, desde_mes = _parsear_mes_anio(options['desde'], '--desde')
        hasta_anio, hasta_mes = _parsear_mes_anio(options['hasta'], '--hasta')

        if (desde_anio, desde_mes) > (hasta_anio, hasta_mes):
            raise CommandError('El período --desde no puede ser posterior a --hasta.')

        propietario_id = options.get('propietario_id')
        if propietario_id is not None:
            existe = PropietarioInmueble.objects.filter(id=propietario_id, portafolio=portafolio).exists()
            if not existe:
                raise CommandError(
                    f'No existe ningún propietario con ID {propietario_id} en la agencia {portafolio.nombre}.'
                )

        sim = simular_recalculo_liquidaciones(
            portafolio=portafolio,
            desde_anio=desde_anio,
            desde_mes=desde_mes,
            hasta_anio=hasta_anio,
            hasta_mes=hasta_mes,
            propietario_id=propietario_id,
        )

        formato = options['formato']
        salida = options.get('salida')

        if formato == 'csv':
            contenido = generar_csv_simulacion_liquidaciones(sim)
            if salida:
                with open(salida, 'wb') as f:
                    f.write(contenido)
                self.stdout.write(self.style.SUCCESS(f'CSV de simulación exportado en: {salida}'))
            else:
                self.stdout.write(contenido.decode('utf-8-sig'))
            return

        if formato == 'xlsx':
            if not salida:
                raise CommandError('Debes indicar --salida ruta/archivo.xlsx cuando uses --formato xlsx.')
            contenido = generar_excel_simulacion_liquidaciones(sim)
            with open(salida, 'wb') as f:
                f.write(contenido)
            self.stdout.write(self.style.SUCCESS(f'Excel de simulación exportado en: {salida}'))
            return

        tot = sim['totales']
        self.stdout.write(self.style.MIGRATE_HEADING('=== Simulación de Recálculo de Liquidaciones (Solo Lectura) ==='))
        self.stdout.write(f"Agencia: {portafolio.nombre} (ID {portafolio.id}) | Política agencia: {portafolio.descripcion_politica_mora}")
        self.stdout.write(f"Rango de meses: {desde_mes:02d}/{desde_anio} al {hasta_mes:02d}/{hasta_anio}")
        self.stdout.write(
            f"Liquidaciones elegibles (PENDIENTE): {tot['elegibles_total']} "
            f"(con cambios: {tot['elegibles_con_cambios']}, revisar manualmente: {tot['revision_manual']})"
        )
        self.stdout.write(f"Liquidaciones excluidas (PAGADO / con transferencia): {tot['excluidas_pagadas']}")
        self.stdout.write(f"Mora total que pasa a agencia: RD$ {tot['mora_pasa_a_agencia']:,.2f}")
        self.stdout.write(
            f"Neto a transferir elegibles: RD$ {tot['neto_actual']:,.2f} -> RD$ {tot['neto_nuevo']:,.2f} "
            f"(Dif: RD$ {tot['diferencia_neto']:,.2f})"
        )

        if sim['filas_elegibles']:
            self.stdout.write('\n--- Detalle por Propietario y Mes (Elegibles) ---')
            for f in sim['filas_elegibles']:
                marca = ' [REVISAR MANUALMENTE]' if f['requiere_revision_manual'] else ''
                estado_cambio = ' [SIN CAMBIOS]' if f['sin_cambios'] else ''
                self.stdout.write(
                    f"  * {f['propietario'].nombre} | {f['mes']:02d}/{f['anio']} | "
                    f"Rentas: {f['rentas_cobradas_actual']:,.2f}->{f['rentas_cobradas_nuevo']:,.2f} | "
                    f"Com: {f['comision_actual']:,.2f}->{f['comision_nueva']:,.2f} | "
                    f"ITBIS sug(18%): {f['itbis_sugerido_actual']:,.2f}->{f['itbis_sugerido_nuevo']:,.2f} | "
                    f"Mora Ag: +{f['mora_pasa_a_agencia']:,.2f} | "
                    f"Neto: {f['neto_actual']:,.2f}->{f['neto_nuevo']:,.2f} (Dif: {f['diferencia_neto']:,.2f})"
                    f"{marca}{estado_cambio}"
                )
                for m in f['motivos_revision']:
                    self.stdout.write(self.style.WARNING(f"      -> {m}"))

        if sim['filas_excluidas']:
            self.stdout.write('\n--- Liquidaciones Excluidas (Ya Pagadas / Con Transferencia) ---')
            for ex in sim['filas_excluidas']:
                self.stdout.write(
                    f"  - Liq #{ex['liquidacion'].id} | {ex['propietario'].nombre} | "
                    f"{ex['mes']:02d}/{ex['anio']} | Neto: RD$ {ex['neto_pagado']:,.2f} | "
                    f"Motivo: {ex['motivo_exclusion']}"
                )

    def _resolver_portafolio(self, agencia, portafolio_id):
        if portafolio_id is not None:
            p = Portafolio.objects.filter(id=portafolio_id).first()
            if not p:
                raise CommandError(f'No existe ningún portafolio con ID {portafolio_id}.')
            return p
        if agencia:
            if str(agencia).isdigit():
                p = Portafolio.objects.filter(id=int(agencia)).first()
                if p:
                    return p
            qs = Portafolio.objects.filter(nombre__icontains=agencia)
            if qs.count() == 1:
                return qs.first()
            if qs.count() > 1:
                nombres = ', '.join(f'{p.id}:{p.nombre}' for p in qs)
                raise CommandError(f"Múltiples agencias coinciden con '{agencia}': {nombres}. Usa --portafolio-id.")
            raise CommandError(f"No se encontró ninguna agencia que coincida con '{agencia}'.")
        raise CommandError('Debes especificar --agencia o --portafolio-id.')
