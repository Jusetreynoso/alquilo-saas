from django.test import TestCase, Client, TransactionTestCase
from django.contrib.auth.models import User
from django.urls import reverse
from datetime import date, timedelta
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
import os
from .models import Portafolio, Propiedad, Inquilino, Contrato, HistorialAumentoRenta, AuditLog, PlanSaaS, SuscripcionCliente, FacturaSaaS, PublicacionMarketplace, ImagenPublicacion, PropietarioInmueble, GastoGeneralPropietario, LiquidacionPropietario, Factura, ReciboPago, MantenimientoUnidad, LiquidacionDepositoInquilino, CargoAdicionalContrato, DetalleFacturaServicio, CargoMora, SolicitudAlquiler, RecordatorioPagoPropietario, PlantillaWhatsApp
from decimal import Decimal

class AlquiloTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        # Create users
        self.user1 = User.objects.create_user(username='propietario1', password='password123')
        self.user2 = User.objects.create_user(username='propietario2', password='password123')
        
        # Create Plan
        self.plan = PlanSaaS.objects.create(nombre='Plan Pro', precio_mensual=10.00, limite_propiedades=100, activo=True)
        
        # Create SuscripcionCliente for both users to bypass SuscripcionMiddleware redirects
        SuscripcionCliente.objects.create(usuario=self.user1, plan_saas=self.plan, estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.user2, plan_saas=self.plan, estado='ACTIVA')
        
        # Create portafolios
        self.portafolio1 = Portafolio.objects.create(nombre='Portafolio 1', propietario=self.user1)
        self.portafolio2 = Portafolio.objects.create(nombre='Portafolio 2', propietario=self.user2)
        
        # Create propiedades
        self.propiedad1 = Propiedad.objects.create(
            portafolio=self.portafolio1,
            nombre_o_numero='Apto 1A',
            estado='DISPONIBLE'
        )
        self.propiedad2 = Propiedad.objects.create(
            portafolio=self.portafolio2,
            nombre_o_numero='Apto 2B',
            estado='DISPONIBLE'
        )
        
        # Create inquilinos
        self.inquilino1 = Inquilino.objects.create(
            nombre='Inquilino Uno',
            telefono='809-111-1111',
            correo='inquilino1@test.com',
            creado_por=self.user1
        )
        self.inquilino2 = Inquilino.objects.create(
            nombre='Inquilino Dos',
            telefono='809-222-2222',
            correo='inquilino2@test.com',
            creado_por=self.user2
        )
        
        # Create contratos
        self.contrato1 = Contrato.objects.create(
            propiedad=self.propiedad1,
            inquilino=self.inquilino1,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=10000.00,
            dia_de_pago=5,
            activo=True
        )

        self.client = Client()

    def tearDown(self):
        from .middleware import _thread_local
        _thread_local.usuario = None
        super().tearDown()

    def test_editar_inquilino_seguridad(self):
        # Login as user2 and try to edit user1's tenant
        self.client.login(username='propietario2', password='password123')
        url = reverse('editar_inquilino', args=[self.inquilino1.id])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404) # Should be forbidden/404 because inquilino1 belongs to user1

        # Login as user1 and edit successfully
        self.client.login(username='propietario1', password='password123')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        
        post_data = {
            'nombre': 'Inquilino Uno Modificado',
            'telefono': '809-999-9999',
            'correo': 'inquilino1_mod@test.com',
            'cedula_o_pasaporte': '001-0000000-0',
            'recibir_alertas_correo': True
        }
        response = self.client.post(url, post_data)
        self.assertEqual(response.status_code, 302) # Redirect to detail
        self.inquilino1.refresh_from_db()
        self.assertEqual(self.inquilino1.nombre, 'Inquilino Uno Modificado')
        self.assertEqual(self.inquilino1.telefono, '809-999-9999')

    def test_registrar_aumento_renta(self):
        self.client.login(username='propietario1', password='password123')
        url = reverse('registrar_aumento_renta', args=[self.contrato1.id])
        
        # Post increase
        post_data = {
            'nuevo_monto': '12500.00',
            'fecha_aumento': '2026-06-01'
        }
        response = self.client.post(url, post_data)
        self.assertEqual(response.status_code, 302) # Redirect to property detail
        
        # Verify contract rent updated
        self.contrato1.refresh_from_db()
        self.assertEqual(float(self.contrato1.monto_renta), 12500.00)
        
        # Verify history created
        aumentos = self.contrato1.aumentos.all()
        self.assertEqual(aumentos.count(), 1)
        aumento = aumentos.first()
        self.assertEqual(float(aumento.monto_anterior), 10000.00)
        self.assertEqual(float(aumento.nuevo_monto), 12500.00)
        self.assertEqual(aumento.fecha_aumento.strftime('%Y-%m-%d'), '2026-06-01')
        self.assertEqual(aumento.usuario, self.user1)
        
        # Verify AuditLog created
        logs = AuditLog.objects.filter(modulo='Contrato', accion='EDITAR')
        self.assertTrue(logs.exists())

    def test_marketplace_acceso_publico(self):
        # Create a public listing
        pub = PublicacionMarketplace.objects.create(
            propiedad=self.propiedad1,
            titulo="Espectacular Apto 1A",
            descripcion="Hermoso apartamento centrico",
            precio_renta=12000.00,
            telefono_contacto="+18095551234",
            creado_por=self.user1
        )
        
        # Test catalog access without logging in
        url_catalogo = reverse('marketplace_catalogo')
        response = self.client.get(url_catalogo)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Espectacular Apto 1A")
        
        # Test detail access without logging in
        url_detalle = reverse('marketplace_detalle', args=[pub.pk])
        response = self.client.get(url_detalle)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Espectacular Apto 1A")

    def test_marketplace_permisos_y_seguridad(self):
        # Ensure anonymous user cannot access creation view
        url_crear = reverse('crear_publicacion_marketplace', args=[self.propiedad1.id])
        response = self.client.get(url_crear)
        self.assertEqual(response.status_code, 302) # Redirect to login

        # Login as user2 (not authorized for propiedad1 which belongs to portafolio1 of user1)
        self.client.login(username='propietario2', password='password123')
        
        # Attempt to view creation page for user1's property
        response = self.client.get(url_crear)
        self.assertEqual(response.status_code, 403) # PermissionDenied

        # Try to post a creation request
        post_data = {
            'titulo': 'Apartamento Fraudulento',
            'descripcion': 'Intento de publicar sin permiso',
            'precio_renta': '15000.00',
            'telefono_contacto': '+18091111111'
        }
        response = self.client.post(url_crear, post_data)
        self.assertEqual(response.status_code, 403) # PermissionDenied

    def test_marketplace_vigencia_y_periodo_de_gracia(self):
        # 1. Active listing (<40 days old)
        pub = PublicacionMarketplace.objects.create(
            propiedad=self.propiedad1,
            titulo="Apto Activo",
            descripcion="Descripción",
            precio_renta=10000.00,
            telefono_contacto="+18090000000",
            creado_por=self.user1,
            fecha_activacion=timezone.now() - timedelta(days=10)
        )
        self.assertEqual(pub.estado_vigencia, 'ACTIVA')
        self.assertEqual(pub.dias_restantes, 35)
        self.assertTrue(pub.esta_visible)

        # 2. Near expiration (40-44 days old)
        pub.fecha_activacion = timezone.now() - timedelta(days=41)
        pub.save()
        self.assertEqual(pub.estado_vigencia, 'PROXIMA_A_VENCER')
        self.assertEqual(pub.dias_restantes, 4)
        self.assertTrue(pub.esta_visible)

        # 3. Expired / In Grace Period (45-49 days old)
        pub.fecha_activacion = timezone.now() - timedelta(days=47)
        pub.save()
        self.assertEqual(pub.estado_vigencia, 'VENCIDA')
        self.assertEqual(pub.dias_restantes, 0)
        self.assertFalse(pub.esta_visible)
        self.assertEqual(pub.dias_gracia_restantes, 3)

        # Public user should get a 404 when viewing an expired listing
        response = self.client.get(reverse('marketplace_detalle', args=[pub.pk]))
        self.assertEqual(response.status_code, 404)

        # Authorized owner can still previsualize it
        self.client.login(username='propietario1', password='password123')
        response = self.client.get(reverse('marketplace_detalle', args=[pub.pk]))
        self.assertEqual(response.status_code, 200)

    def test_marketplace_borrado_fisico_multimedia(self):
        # Create public listing
        pub = PublicacionMarketplace.objects.create(
            propiedad=self.propiedad1,
            titulo="Apto con Fotos",
            descripcion="Fotos de prueba",
            precio_renta=10000.00,
            telefono_contacto="+18095559999",
            creado_por=self.user1
        )
        
        # Mock simple image upload
        image_content = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82'
        uploaded_image = SimpleUploadedFile("test_prop_photo.png", image_content, content_type="image/png")
        
        img_instance = ImagenPublicacion.objects.create(
            publicacion=pub,
            imagen=uploaded_image
        )
        
        # Verify file physically exists on disk
        img_path = img_instance.imagen.path
        self.assertTrue(os.path.exists(img_path))
        
        # Delete listing and ensure file is physically deleted from disk
        pub.delete()
        self.assertFalse(os.path.exists(img_path))

    def test_marketplace_limpieza_automatica_50_dias(self):
        # Create listing older than 50 days
        pub = PublicacionMarketplace.objects.create(
            propiedad=self.propiedad1,
            titulo="Apto Abandonado",
            descripcion="Anuncio sin accion",
            precio_renta=10000.00,
            telefono_contacto="+18091234567",
            creado_por=self.user1,
            fecha_activacion=timezone.now() - timedelta(days=52)
        )
        
        # Mock image
        image_content = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82'
        uploaded_image = SimpleUploadedFile("abandoned_photo.png", image_content, content_type="image/png")
        img_instance = ImagenPublicacion.objects.create(
            publicacion=pub,
            imagen=uploaded_image
        )
        img_path = img_instance.imagen.path
        self.assertTrue(os.path.exists(img_path))
        
        # Trigger dynamic cleanup by querying public catalog view
        response = self.client.get(reverse('marketplace_catalogo'))
        self.assertEqual(response.status_code, 200)
        
        # Verify the listing record is completely purged from DB
        self.assertFalse(PublicacionMarketplace.objects.filter(pk=pub.pk).exists())
        # Verify the media file is physically deleted from disk
        self.assertFalse(os.path.exists(img_path))

    def test_propietario_inmueble_crud(self):
        self.client.login(username='propietario1', password='password123')
        
        # 1. Crear Propietario Inmueble
        post_data = {
            'nombre': 'Don Carlos Almonte',
            'cedula_o_rnc': '001-1234567-8',
            'telefono': '809-555-4321',
            'correo': 'carlos@almonte.com',
            'tipo_comision': 'PORCENTAJE',
            'porcentaje_comision': '10.00',
            'banco_nombre': 'Banco Popular',
            'numero_cuenta': '123456789',
            'activo': True
        }
        res = self.client.post(reverse('crear_propietario'), post_data)
        self.assertEqual(res.status_code, 302)
        
        prop_owner = PropietarioInmueble.objects.get(nombre='Don Carlos Almonte')
        self.assertEqual(prop_owner.portafolio, self.portafolio1)
        self.assertEqual(float(prop_owner.porcentaje_comision), 10.00)
        
        # 2. Asignar propietario a una propiedad existente
        self.propiedad1.propietario_inmueble = prop_owner
        self.propiedad1.save()
        self.assertEqual(self.propiedad1.propietario_inmueble, prop_owner)

    def test_calculo_liquidacion_propietario(self):
        self.client.login(username='propietario1', password='password123')
        
        # Crear Propietario con 10% de comisión
        owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Doña Maria Lopez',
            tipo_comision='PORCENTAJE',
            porcentaje_comision=10.00
        )
        self.propiedad1.propietario_inmueble = owner
        self.propiedad1.save()
        
        # Simulamos cobro de factura de 20,000 en el mes actual
        hoy = date.today()
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=hoy,
            fecha_vencimiento=hoy,
            monto_base=20000.00,
            concepto='Renta Prueba Liquidacion',
            estado='PAGADA'
        )
        ReciboPago.objects.create(
            factura=factura,
            fecha_pago=hoy,
            monto_pagado=20000.00,
            metodo_pago='TRANSFERENCIA'
        )
        
        # Registramos mantenimiento directo de $2,000
        MantenimientoUnidad.objects.create(
            propiedad=self.propiedad1,
            descripcion='Reparación Tubería',
            costo=2000.00,
            estado='COMPLETADO',
            fecha_reporte=hoy
        )
        
        # Registramos Gasto General de $1,000 (Gestión Legal)
        GastoGeneralPropietario.objects.create(
            portafolio=self.portafolio1,
            propietario_inmueble=owner,
            concepto='Honorarios Abogado Contrato',
            monto=1000.00,
            categoria='GESTION_LEGAL',
            fecha=hoy
        )
        
        # Consultamos el reporte de liquidación
        url = f"{reverse('reporte_propietario')}?propietario_id={owner.id}&mes={hoy.month}&anio={hoy.year}"
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        
        # Comprobamos cálculos:
        # Total Cobrado = 20,000
        # Comisión (10%) = 2,000
        # Gastos Propiedad = 2,000
        # Gastos Generales = 1,000
        # Total Deducciones = 5,000
        # Neto a Liquidar = 20,000 - 5,000 = 15,000
        self.assertEqual(float(res.context['total_ingresos']), 20000.00)
        self.assertEqual(float(res.context['monto_comision']), 2000.00)
        self.assertEqual(float(res.context['total_gastos_propiedades']), 2000.00)
        self.assertEqual(float(res.context['total_gastos_generales']), 1000.00)
        self.assertEqual(float(res.context['total_deducciones']), 5000.00)
        self.assertEqual(float(res.context['neto_a_liquidar']), 15000.00)
        
        # Procesamos la liquidación oficial
        liq_url = reverse('procesar_liquidacion_propietario', args=[owner.id])
        post_liq = {
            'mes': hoy.month,
            'anio': hoy.year,
            'fecha_pago': hoy.strftime('%Y-%m-%d'),
            'metodo_pago': 'TRANSFERENCIA',
            'referencia_transaccion': 'TXN-TEST-12345'
        }
        res_post = self.client.post(liq_url, post_liq)
        self.assertEqual(res_post.status_code, 302)
        
        liq = LiquidacionPropietario.objects.get(propietario_inmueble=owner, periodo_mes=hoy.month, periodo_anio=hoy.year)
        self.assertEqual(float(liq.monto_neto_pagado), 15000.00)
        self.assertEqual(liq.estado, 'PAGADO')

    def test_reporte_propietario_deuda_con_abonos(self):
        self.client.login(username='propietario1', password='password123')
        
        # Asignar un propietario a la propiedad
        owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Don Juan',
            porcentaje_comision=Decimal('10.00'),
            tipo_comision='PORCENTAJE'
        )
        self.propiedad1.propietario_inmueble = owner
        self.propiedad1.estado = 'OCUPADO'
        self.propiedad1.save()

        # Crear 2 facturas atrasadas de 8,250 cada una
        f1 = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 9, 1),
            fecha_vencimiento=date(2026, 9, 5),
            monto_base=Decimal('8250.00'),
            monto_renta=Decimal('8250.00'),
            concepto='Alquiler Septiembre 2026',
            estado='ATRASADA'
        )
        f2 = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('8250.00'),
            monto_renta=Decimal('8250.00'),
            concepto='Alquiler Octubre 2026',
            estado='ATRASADA'
        )

        # Inquilino realiza un abono de 7,960 a la factura 1 (quedando 290 de saldo en f1)
        ReciboPago.objects.create(
            factura=f1,
            fecha_pago=date(2026, 10, 15),
            monto_pagado=Decimal('7960.00'),
            metodo_pago='TRANSFERENCIA',
            registrado_por=self.user1
        )

        # Verificar saldos individuales
        self.assertEqual(f1.saldo_pendiente, Decimal('290.00'))
        self.assertEqual(f2.saldo_pendiente, Decimal('8250.00'))

        # Consultar reporte de propietario para el mes de octubre
        url = f"{reverse('reporte_propietario')}?propietario_id={owner.id}&mes=10&anio=2026"
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)

        # Cobrado en el mes debe ser 7,960.00
        self.assertEqual(float(res.context['total_ingresos']), 7960.00)

        # Deuda pendiente en la situación detallada de la propiedad debe ser 290 + 8250 = 8540.00
        # (Y NUNCA 16500.00 que ignoraba los abonos)
        sit_prop = res.context['situacion_propiedades'][0]
        self.assertEqual(sit_prop['cobrado'], Decimal('7960.00'))
        self.assertEqual(sit_prop['deuda'], Decimal('8540.00'))
        self.assertEqual(res.context['total_morosidad'], Decimal('8540.00'))

    def test_finalizar_contrato_y_liquidacion_deposito(self):
        self.client.login(username='propietario1', password='password123')
        
        # Asignamos depósito de 20,000 al contrato 1
        self.contrato1.monto_deposito = 20000.00
        self.contrato1.save()
        
        url_get = reverse('finalizar_contrato', args=[self.contrato1.id])
        res_get = self.client.get(url_get)
        self.assertEqual(res_get.status_code, 200)
        self.assertIn(f'value="{date.today().strftime("%Y-%m-%d")}"', res_get.content.decode('utf-8'))
        
        # Procesamos la finalización con $3,000 de deducción por daños (sin enviar monto_deduccion_facturas manualmente)
        post_data = {
            'monto_deduccion_danos': '3000.00',
            'fecha_liquidacion': date.today().strftime('%Y-%m-%d'),
            'metodo_devolucion': 'TRANSFERENCIA',
            'referencia_pago': 'TXN-FINIQUITO-999',
            'detalles_danos': 'Pintura y cambio de cerraduras'
        }
        res_post = self.client.post(url_get, post_data)
        self.assertEqual(res_post.status_code, 302) # Redirige al acta imprimible
        
        # Verificamos estado del contrato y propiedad
        self.contrato1.refresh_from_db()
        self.propiedad1.refresh_from_db()
        self.assertFalse(self.contrato1.activo)
        self.assertEqual(self.propiedad1.estado, 'DISPONIBLE')
        
        # Verificamos registro de liquidación de depósito
        liq = LiquidacionDepositoInquilino.objects.get(contrato=self.contrato1)
        self.assertEqual(float(liq.monto_deposito_original), 20000.00)
        self.assertEqual(float(liq.monto_deduccion_danos), 3000.00)
        self.assertEqual(float(liq.monto_neto_devuelto), 17000.00) # 20,000 - 3,000 = 17,000
        self.assertEqual(liq.estado, 'DEVUELTO')

        # Verificamos que el historial se conserve en la propiedad y en el perfil del inquilino
        res_prop = self.client.get(reverse('detalle_propiedad', args=[self.propiedad1.id]))
        self.assertEqual(res_prop.status_code, 200)
        self.assertContains(res_prop, 'Historial de Inquilinos Anteriores')
        self.assertContains(res_prop, self.inquilino1.nombre)

        res_lista_inq = self.client.get(reverse('lista_inquilinos'))
        self.assertEqual(res_lista_inq.status_code, 200)
        self.assertContains(res_lista_inq, self.inquilino1.nombre)
        self.assertContains(res_lista_inq, 'Histórico')

        res_inq = self.client.get(reverse('detalle_inquilino', args=[self.inquilino1.id]))
        self.assertEqual(res_inq.status_code, 200)
        self.assertContains(res_inq, 'Comportamiento e Historial del Inquilino')
        self.assertContains(res_inq, 'Ver Finiquito')

    def test_historial_precios_y_mapa_propiedades(self):
        # 1. Asignar coordenadas y precio sugerido a propiedad1
        self.propiedad1.precio_alquiler_sugerido = 15000.00
        self.propiedad1.latitud = 18.486058
        self.propiedad1.longitud = -69.931211
        self.propiedad1.save()
        
        # 2. Registrar cambio de precio mediante la vista
        self.client.login(username='propietario1', password='password123')
        url_cambio = reverse('registrar_cambio_precio_propiedad', args=[self.propiedad1.id])
        post_data = {
            'nuevo_precio': '17500.00',
            'motivo': 'AJUSTE_MERCADO',
            'fecha_cambio': date.today().strftime('%Y-%m-%d'),
            'notas': 'Aumento general del sector'
        }
        response = self.client.post(url_cambio, post_data)
        self.assertEqual(response.status_code, 302)
        
        # Verificamos actualización en Propiedad y en HistorialPrecioPropiedad
        self.propiedad1.refresh_from_db()
        self.assertEqual(float(self.propiedad1.precio_alquiler_sugerido), 17500.00)
        self.assertEqual(self.propiedad1.historial_precios.count(), 1)
        hist = self.propiedad1.historial_precios.first()
        self.assertEqual(float(hist.precio_anterior), 15000.00)
        self.assertEqual(float(hist.nuevo_precio), 17500.00)
        
        # 3. Probar vista mapa global
        url_mapa = reverse('mapa_propiedades_global')
        res_mapa = self.client.get(url_mapa)
        self.assertEqual(res_mapa.status_code, 200)
        self.assertIn('Apto 1A', res_mapa.content.decode('utf-8'))

    def test_respaldos_y_papelera_reciclaje(self):
        self.client.login(username='propietario1', password='password123')
        
        # 1. Probar vista panel respaldos
        res_respaldos = self.client.get(reverse('respaldos_exportacion'))
        self.assertEqual(res_respaldos.status_code, 200)
        
        # Crear registros de propietario, mantenimiento, gastos y recordatorios para asegurar que se exportan sin error 500
        from .models import PropietarioInmueble, MantenimientoUnidad, GastoGeneralPropietario, RecordatorioPagoPropietario
        prop_inm = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Don Ramon',
            telefono='809-999-9999'
        )
        self.propiedad1.propietario_inmueble = prop_inm
        self.propiedad1.save()

        MantenimientoUnidad.objects.create(
            propiedad=self.propiedad1,
            categoria='REPARACION',
            descripcion='Reparación de fuga en baño principal',
            costo=Decimal('1500.00')
        )
        GastoGeneralPropietario.objects.create(
            portafolio=self.portafolio1,
            concepto='Honorarios legales contrato',
            monto=Decimal('2500.00'),
            fecha=date.today()
        )
        RecordatorioPagoPropietario.objects.create(
            portafolio=self.portafolio1,
            propietario=prop_inm,
            titulo='Recordatorio de Pago Quincenal',
            fecha_recordatorio=date.today(),
            monto_sugerido=Decimal('18000.00')
        )

        # 2. Probar exportar datos en ZIP/CSV
        res_export_datos = self.client.get(reverse('exportar_datos_csv_zip'))
        self.assertEqual(res_export_datos.status_code, 200)
        self.assertEqual(res_export_datos['Content-Type'], 'application/zip')
        
        # Verificar contenido del zip
        import zipfile, io
        with zipfile.ZipFile(io.BytesIO(res_export_datos.content)) as zf:
            nombres = zf.namelist()
            self.assertIn('1_Propietarios.csv', nombres)
            self.assertIn('2_Propiedades_Inmuebles.csv', nombres)
            self.assertIn('3_Inquilinos.csv', nombres)
            self.assertIn('4_Contratos.csv', nombres)
            self.assertIn('5_Facturas.csv', nombres)
            self.assertIn('6_Recibos_y_Cobros.csv', nombres)
            self.assertIn('7_Gastos_Mantenimiento_Unidades.csv', nombres)
            self.assertIn('8_Gastos_Generales_Deducciones.csv', nombres)
            self.assertIn('10_Recordatorios_Pagos_Propietarios.csv', nombres)
            self.assertIn('11_Solicitudes_Alquiler.csv', nombres)
            mantenimiento_csv = zf.read('7_Gastos_Mantenimiento_Unidades.csv').decode('utf-8-sig')
            self.assertIn('Reparación de fuga en baño principal', mantenimiento_csv)

        # 3. Probar exportar archivos adjuntos en ZIP incluyendo solicitudes de alquiler
        sol_test = SolicitudAlquiler.objects.create(
            propiedad=self.propiedad1,
            nombre_completo='Juan Perez Solicitante',
            cedula='001-1234567-8',
            adjunto_cedula_solicitante=SimpleUploadedFile("cedula_juan.pdf", b"%PDF-1.4 test content", content_type="application/pdf"),
            adjunto_ingresos_solicitante=SimpleUploadedFile("ingresos_juan.pdf", b"%PDF-1.4 test income", content_type="application/pdf"),
        )
        res_export_archivos = self.client.get(reverse('exportar_archivos_adjuntos_zip'))
        self.assertEqual(res_export_archivos.status_code, 200)
        self.assertEqual(res_export_archivos['Content-Type'], 'application/zip')
        with zipfile.ZipFile(io.BytesIO(res_export_archivos.content)) as zf_archivos:
            nombres_archivos = zf_archivos.namelist()
            self.assertTrue(len(nombres_archivos) > 0)
            self.assertTrue(any('8_Solicitudes_Alquiler' in n for n in nombres_archivos))

        # 4. Probar eliminar propiedad y recuperarla desde papelera
        self.propiedad1.is_deleted = True
        self.propiedad1.save()
        
        res_papelera = self.client.get(reverse('papelera_reciclaje'))
        self.assertEqual(res_papelera.status_code, 200)
        self.assertIn('Apto 1A', res_papelera.content.decode('utf-8'))
        
        # Restaurar
        url_restaurar = reverse('restaurar_propiedad', args=[self.propiedad1.id])
        res_restaurar = self.client.post(url_restaurar)
        self.assertEqual(res_restaurar.status_code, 302)
        
        self.propiedad1.refresh_from_db()
        self.assertFalse(self.propiedad1.is_deleted)

    def test_nuevas_funcionalidades_garante_y_custodia(self):
        from .models import SolicitudAlquiler
        
        # 1. Probar custodia de depósito en contrato
        self.contrato1.custodia_deposito = 'BANCO_CONSIGNACION'
        self.contrato1.detalles_custodia_deposito = 'Consignación No. 998877 Banco Agrícola'
        self.contrato1.save()
        self.assertEqual(self.contrato1.custodia_deposito, 'BANCO_CONSIGNACION')

        # 2. Crear solicitud con fiador y devolverla para corrección
        solicitud = SolicitudAlquiler.objects.create(
            propiedad=self.propiedad1,
            nombre_completo='Prospecto Prueba',
            cedula='402-0000000-1',
            tiene_fiador=True,
            fiador_nombre='Garante Prueba',
            fiador_cedula='001-0000000-2'
        )
        self.client.login(username='propietario1', password='password123')
        
        url_devolver = reverse('devolver_solicitud_alquiler', args=[solicitud.id])
        res_devolver = self.client.post(url_devolver, {'motivo_devolucion': 'Fiador no califica, favor cambiar.'})
        self.assertEqual(res_devolver.status_code, 302)
        
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, 'DEVUELTA_PARA_CORRECCION')
        self.assertEqual(solicitud.motivo_devolucion, 'Fiador no califica, favor cambiar.')

        # 3. Probar impresión de Estado de Situación de Propiedades
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Test',
            cedula_o_rnc='402-1234567-8'
        )
        self.propiedad1.propietario_inmueble = prop_owner
        self.propiedad1.save()
        
        url_situacion_pdf = reverse('imprimir_estado_situacion_propietario', args=[prop_owner.id])
        res_situacion_pdf = self.client.get(url_situacion_pdf)
        self.assertEqual(res_situacion_pdf.status_code, 200)
        self.assertIn('ESTADO DE SITUACIÓN DE INMUEBLES', res_situacion_pdf.content.decode('utf-8'))

    def test_superuser_cambiar_password(self):
        # 1. Non-superuser cannot change user2 password
        self.client.login(username='propietario1', password='password123')
        url = reverse('cambiar_password', args=[self.user2.id])
        res_denied = self.client.get(url)
        self.assertEqual(res_denied.status_code, 302)

        # 2. Superuser can access and change user2 password
        superuser = User.objects.create_superuser(username='superadmin', password='adminpassword', email='admin@test.com')
        SuscripcionCliente.objects.create(usuario=superuser, plan_saas=self.plan, estado='ACTIVA')
        
        self.client.login(username='superadmin', password='adminpassword')
        res_get = self.client.get(url)
        self.assertEqual(res_get.status_code, 200)

        res_post = self.client.post(url, {'password': 'newpassword123'})
        self.assertEqual(res_post.status_code, 302)
        self.assertRedirects(res_post, reverse('saas_master_control'))

        # Check password changed
        self.client.logout()
        login_success = self.client.login(username='propietario2', password='newpassword123')
        self.assertTrue(login_success)

    def test_recibo_ingresos_y_recordatorio_vencimiento_contrato(self):
        # 1. Probar que el recibo impreso diga "RECIBO DE INGRESOS"
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date.today(),
            fecha_vencimiento=date.today(),
            monto_base=10000.00,
            estado='PAGADA',
            concepto='Alquiler del mes'
        )
        recibo = ReciboPago.objects.create(
            factura=factura,
            monto_pagado=10000.00,
            fecha_pago=date.today(),
            registrado_por=self.user1
        )
        self.client.login(username='propietario1', password='password123')
        url_recibo = reverse('imprimir_recibo', args=[recibo.id])
        res_recibo = self.client.get(url_recibo)
        self.assertEqual(res_recibo.status_code, 200)
        self.assertIn('RECIBO DE INGRESOS', res_recibo.content.decode('utf-8'))

        # 2. Probar recordatorio de vencimiento de contrato en el Dashboard
        self.contrato1.fecha_fin = date.today() + timedelta(days=20)
        self.contrato1.recordatorio_vencimiento_meses = 1
        self.contrato1.save()

        res_dashboard = self.client.get(reverse('dashboard'))
        self.assertEqual(res_dashboard.status_code, 200)
        self.assertIn('Recordatorio de Vencimiento de Contratos', res_dashboard.content.decode('utf-8'))
        self.assertIn('Vence en 20 días', res_dashboard.content.decode('utf-8'))

    def test_reporte_movimientos_detallados_excel_y_correo(self):
        self.client.login(username='propietario1', password='password123')
        
        # 1. Probar carga HTML de reporte movimientos detallados
        url_reporte = reverse('reporte_movimientos_detallados')
        res_rep = self.client.get(url_reporte)
        self.assertEqual(res_rep.status_code, 200)
        self.assertIn('Reporte Detallado de Ingresos y Gastos', res_rep.content.decode('utf-8'))

        # 2. Probar descarga de Excel (.xlsx)
        url_excel = reverse('exportar_movimientos_excel')
        res_excel = self.client.get(url_excel)
        self.assertEqual(res_excel.status_code, 200)
        self.assertEqual(res_excel['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        # 3. Probar envío de reporte por correo
        url_email = reverse('enviar_movimientos_correo')
        res_email = self.client.post(url_email, {'email_destino': 'contador@test.com'})
        self.assertEqual(res_email.status_code, 302)

    def test_reporte_estado_propiedades_propietario(self):
        self.client.login(username='propietario1', password='password123')
        
        # 1. Probar vista HTML del reporte
        url_reporte = reverse('reporte_estado_propiedades_propietario')
        res = self.client.get(url_reporte)
        self.assertEqual(res.status_code, 200)
        self.assertIn('Estado Mensual de Propiedades por Propietario', res.content.decode('utf-8'))

        # 2. Probar exportación a Excel (.xlsx)
        url_excel = reverse('exportar_estado_propiedades_excel')
        res_excel = self.client.get(url_excel)
        self.assertEqual(res_excel.status_code, 200)
        self.assertEqual(res_excel['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        # 3. Probar vista de impresión PDF
        url_print = reverse('imprimir_estado_propiedades_propietario')
        res_print = self.client.get(url_print)
        self.assertEqual(res_print.status_code, 200)
        self.assertIn('Estado Mensual de Inmuebles por Propietario', res_print.content.decode('utf-8'))

    def test_cargos_adicionales_contrato(self):
        # 1. Agregar cargos adicionales recurrentes
        cargo1 = CargoAdicionalContrato.objects.create(
            contrato=self.contrato1,
            categoria='MANTENIMIENTO',
            monto=Decimal('2500.00'),
            activo=True
        )
        cargo2 = CargoAdicionalContrato.objects.create(
            contrato=self.contrato1,
            categoria='AGUA',
            monto=Decimal('300.00'),
            activo=True
        )
        self.assertEqual(self.contrato1.total_cargos_adicionales, Decimal('2800.00'))
        self.assertEqual(self.contrato1.total_cuota_mensual, Decimal('12800.00'))
        self.assertEqual(cargo1.nombre_mostrar, 'Mantenimiento')

    def test_crear_factura_manual_view(self):
        # 1. Non-superuser debe ser rechazado
        self.client.login(username='propietario1', password='password123')
        url = reverse('crear_factura_manual')
        res_denied = self.client.get(url + f'?contrato_id={self.contrato1.id}')
        self.assertEqual(res_denied.status_code, 302) # Redirige con mensaje de error
        self.assertRedirects(res_denied, reverse('lista_facturas_global'))

        # 2. Superuser sí tiene acceso para onboarding y facturación extraordinaria
        self.user1.is_superuser = True
        self.user1.save()

        res_get = self.client.get(url + f'?contrato_id={self.contrato1.id}')
        self.assertEqual(res_get.status_code, 200)
        self.assertIn('Generar Factura Manual / Días Anteriores', res_get.content.decode('utf-8'))

        # Probar filtro por portafolio para Superusuario
        res_filtro = self.client.get(url + f'?portafolio_id={self.portafolio1.id}')
        self.assertEqual(res_filtro.status_code, 200)
        self.assertIn('portafolios', res_filtro.context)
        self.assertIn('Filtrar por Portafolio', res_filtro.content.decode('utf-8'))

        # Probar POST creando factura manual para días anteriores con concepto personalizado
        post_data = {
            'contrato': self.contrato1.id,
            'fecha_emision': '2026-10-15',
            'fecha_vencimiento': '2026-10-25',
            'monto_renta': '5000.00',
            'concepto': 'Días anteriores del 15 al 30 de Octubre 2026',
            'extra_categoria[]': ['MANTENIMIENTO', 'AGUA'],
            'extra_concepto[]': ['Mantenimiento proporcional', 'Cuota de agua'],
            'extra_monto[]': ['1000.00', '200.00']
        }
        res_post = self.client.post(url, post_data)
        self.assertEqual(res_post.status_code, 302)

        # Verificar factura creada
        factura = Factura.objects.filter(contrato=self.contrato1, concepto='Días anteriores del 15 al 30 de Octubre 2026').first()
        self.assertIsNotNone(factura)
        self.assertEqual(factura.monto_renta, Decimal('5000.00'))
        self.assertEqual(factura.monto_servicios, Decimal('1200.00'))
        self.assertEqual(factura.monto_base, Decimal('6200.00'))
        self.assertEqual(factura.detalles_servicios.count(), 2)
        self.assertEqual(factura.estado, 'ATRASADA') # Porque vencimiento (2026-10-25) es anterior a hoy

        # Probar POST creando factura manual CON MORA aplicada
        post_data_mora = {
            'contrato': self.contrato1.id,
            'fecha_emision': '2026-09-01',
            'fecha_vencimiento': '2026-09-10',
            'monto_renta': '10000.00',
            'concepto': 'Renta Septiembre con Mora Manual',
            'aplicar_mora': 'on',
            'monto_mora': '1000.00'
        }
        res_post_mora = self.client.post(url, post_data_mora)
        self.assertEqual(res_post_mora.status_code, 302)

        factura_mora = Factura.objects.filter(contrato=self.contrato1, concepto='Renta Septiembre con Mora Manual').first()
        self.assertIsNotNone(factura_mora)
        self.assertEqual(factura_mora.monto_renta, Decimal('10000.00'))
        self.assertEqual(factura_mora.total_mora, Decimal('1000.00'))
        self.assertEqual(factura_mora.monto_total_con_mora, Decimal('11000.00'))
        self.assertEqual(factura_mora.moras.count(), 1)
        self.assertEqual(factura_mora.estado, 'ATRASADA')

        # Restaurar usuario
        self.user1.is_superuser = False
        self.user1.save()

    def test_gestionar_servicios_contrato_view(self):
        self.client.login(username='propietario1', password='password123')
        url = reverse('gestionar_servicios_contrato', args=[self.contrato1.id])

        # Probar GET
        res_get = self.client.get(url)
        self.assertEqual(res_get.status_code, 200)
        self.assertIn('Servicios Adicionales Recurrentes', res_get.content.decode('utf-8'))

        # Probar POST configurando Agua (500) y Luz de Bomba (350)
        post_data = {
            'cargo_categoria[]': ['AGUA', 'LUZ_BOMBA'],
            'cargo_concepto[]': ['Agua potable residencial', 'Bomba sumergible'],
            'cargo_monto[]': ['500.00', '350.00']
        }
        res_post = self.client.post(url, post_data)
        self.assertEqual(res_post.status_code, 302)

        self.contrato1.refresh_from_db()
        self.assertEqual(self.contrato1.cargos_adicionales.count(), 2)
        self.assertEqual(self.contrato1.total_cargos_adicionales, Decimal('850.00'))
        self.assertEqual(self.contrato1.total_cuota_mensual, Decimal('10850.00'))

    def test_orden_abono_mora_servicios_alquiler(self):
        # Crear factura con: Alquiler 10,000, Servicios 2,000, Mora 1,000 (Total deuda: 13,000)
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('12000.00'),
            monto_renta=Decimal('10000.00'),
            monto_servicios=Decimal('2000.00'),
            concepto='Factura Octubre 2026',
            estado='ATRASADA'
        )
        CargoMora.objects.create(
            factura=factura,
            monto=Decimal('1000.00'),
            mes_aplicado=10,
            anio_aplicado=2026
        )

        self.assertEqual(factura.monto_total_con_mora, Decimal('13000.00'))
        self.assertEqual(factura.saldo_mora_pendiente, Decimal('1000.00'))
        self.assertEqual(factura.saldo_servicios_pendiente, Decimal('2000.00'))
        self.assertEqual(factura.saldo_renta_pendiente, Decimal('10000.00'))

        # ABONO 1: Inquilino abona RD$ 1,500
        # Orden de imputación: 1. Mora (1,000), 2. Servicios (500), 3. Alquiler (0)
        recibo1 = ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date(2026, 10, 10),
            monto_pagado=Decimal('1500.00'),
            registrado_por=self.user1
        )
        self.assertEqual(recibo1.monto_a_mora, Decimal('1000.00'))
        self.assertEqual(recibo1.monto_a_servicios, Decimal('500.00'))
        self.assertEqual(recibo1.monto_a_renta, Decimal('0.00'))

        # Verificación de saldos tras Abono 1
        self.assertEqual(factura.saldo_mora_pendiente, Decimal('0.00'))
        self.assertEqual(factura.saldo_servicios_pendiente, Decimal('1500.00'))
        self.assertEqual(factura.saldo_renta_pendiente, Decimal('10000.00'))
        self.assertEqual(factura.saldo_pendiente, Decimal('11500.00'))
        self.assertFalse(factura.renta_esta_saldada)

        # ABONO 2: Inquilino abona RD$ 2,000
        # Orden de imputación: 1. Mora (0 porque ya está en 0), 2. Servicios (1,500), 3. Alquiler (500)
        recibo2 = ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date(2026, 10, 15),
            monto_pagado=Decimal('2000.00'),
            registrado_por=self.user1
        )
        self.assertEqual(recibo2.monto_a_mora, Decimal('0.00'))
        self.assertEqual(recibo2.monto_a_servicios, Decimal('1500.00'))
        self.assertEqual(recibo2.monto_a_renta, Decimal('500.00'))

        # Verificación de saldos tras Abono 2
        self.assertEqual(factura.saldo_mora_pendiente, Decimal('0.00'))
        self.assertEqual(factura.saldo_servicios_pendiente, Decimal('0.00'))
        self.assertEqual(factura.saldo_renta_pendiente, Decimal('9500.00'))
        self.assertEqual(factura.saldo_pendiente, Decimal('9500.00'))
        self.assertFalse(factura.renta_esta_saldada)

        # PAGO FINAL: Inquilino salda los RD$ 9,500 restantes
        recibo3 = ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date(2026, 10, 20),
            monto_pagado=Decimal('9500.00'),
            registrado_por=self.user1
        )
        self.assertEqual(recibo3.monto_a_mora, Decimal('0.00'))
        self.assertEqual(recibo3.monto_a_servicios, Decimal('0.00'))
        self.assertEqual(recibo3.monto_a_renta, Decimal('9500.00'))

        self.assertEqual(factura.saldo_renta_pendiente, Decimal('0.00'))
        self.assertEqual(factura.saldo_pendiente, Decimal('0.00'))
        self.assertTrue(factura.renta_esta_saldada)

    def test_comision_abogados_excluye_servicios_y_mora(self):
        # Crear propietario con 10% de comisión
        propietario = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Don Basora',
            porcentaje_comision=Decimal('10.00'),
            tipo_comision='PORCENTAJE'
        )
        self.propiedad1.propietario_inmueble = propietario
        self.propiedad1.save()

        # Factura: Alquiler 10,000, Servicios 3,000
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('13000.00'),
            monto_renta=Decimal('10000.00'),
            monto_servicios=Decimal('3000.00'),
            concepto='Renta y Mantenimiento Noviembre 2026',
            estado='PENDIENTE'
        )

        # Cobro completo de los 13,000
        recibo = ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date(2026, 11, 2),
            monto_pagado=Decimal('13000.00'),
            registrado_por=self.user1
        )
        self.assertEqual(recibo.monto_a_servicios, Decimal('3000.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('10000.00'))

        self.client.login(username='propietario1', password='password123')
        # Procesar liquidación del propietario
        url_liq = reverse('procesar_liquidacion_propietario', args=[propietario.id])
        res = self.client.post(url_liq, {
            'mes': 11,
            'anio': 2026,
            'metodo_pago': 'TRANSFERENCIA'
        })
        self.assertEqual(res.status_code, 302)

        liquidacion = LiquidacionPropietario.objects.get(
            propietario_inmueble=propietario,
            periodo_mes=11,
            periodo_anio=2026
        )
        # Total cobrado es 13,000
        self.assertEqual(liquidacion.monto_rentas_cobradas, Decimal('13000.00'))
        # Comisión del 10% es SOLO sobre los 10,000 de renta = 1,000 (NO sobre 13,000 que daría 1,300)
        self.assertEqual(liquidacion.monto_comision, Decimal('1000.00'))
        # Neto pagado al propietario: 13,000 - 1,000 = 12,000
        self.assertEqual(liquidacion.monto_neto_pagado, Decimal('12000.00'))

        # Verificar que imprimir_liquidacion_propietario (PDF) también calcula la comisión solo sobre la renta
        url_pdf = f"{reverse('imprimir_liquidacion_propietario', args=[propietario.id])}?mes=11&anio=2026"
        res_pdf = self.client.get(url_pdf)
        self.assertEqual(res_pdf.status_code, 200)
        self.assertEqual(res_pdf.context['total_ingresos'], Decimal('13000.00'))
        self.assertEqual(res_pdf.context['total_renta_cobrada'], Decimal('10000.00'))
        self.assertEqual(res_pdf.context['total_servicios_cobrados'], Decimal('3000.00'))
        self.assertEqual(res_pdf.context['monto_comision'], Decimal('1000.00'))
        self.assertEqual(res_pdf.context['neto_a_pagar'], Decimal('12000.00'))
        content_pdf = res_pdf.content.decode('utf-8')
        self.assertIn('$1,000.00', content_pdf)
        self.assertIn('$12,000.00', content_pdf)

    def test_mora_continua_calculandose_hasta_saldar_alquiler(self):
        from django.core.management import call_command
        # Factura vencida donde inquilino solo pagó servicios pero debe el alquiler
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date.today() - timedelta(days=40),
            fecha_vencimiento=date.today() - timedelta(days=20),
            monto_base=Decimal('12000.00'),
            monto_renta=Decimal('10000.00'),
            monto_servicios=Decimal('2000.00'),
            concepto='Factura Vencida',
            estado='PENDIENTE'
        )
        self.contrato1.porcentaje_mora = Decimal('10.00')
        self.contrato1.save()

        # Inquilino abonó 2,000 (cubrió los servicios, pero alquiler sigue debiéndose: 10,000)
        ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date.today() - timedelta(days=10),
            monto_pagado=Decimal('2000.00'),
            registrado_por=self.user1
        )
        self.assertEqual(factura.saldo_servicios_pendiente, Decimal('0.00'))
        self.assertEqual(factura.saldo_renta_pendiente, Decimal('10000.00'))

        # Ejecutamos cron de facturación diaria
        call_command('facturar_saas_diario')

        factura.refresh_from_db()
        self.assertEqual(factura.estado, 'ATRASADA')
        # Debe haberse generado mora sobre los 10,000 de alquiler pendiente (10% = 1,000)
        mora = CargoMora.objects.filter(factura=factura, mes_aplicado=date.today().month, anio_aplicado=date.today().year).first()
        self.assertIsNotNone(mora)
        self.assertEqual(mora.monto, Decimal('1000.00'))

    def test_liquidacion_con_comprobante_adjunto_y_whatsapp(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        # Propietario en portafolio 1
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Don Basora',
            telefono='809-555-1234',
            banco_nombre='Banco Popular Dominicano',
            tipo_cuenta='Corriente',
            numero_cuenta='789456123'
        )
        self.propiedad1.propietario_inmueble = prop_owner
        self.propiedad1.save()

        self.client.login(username='propietario1', password='password123')
        url = reverse('procesar_liquidacion_propietario', args=[prop_owner.id])

        pdf_dummy = SimpleUploadedFile("comprobante_transferencia.pdf", b"%PDF-1.4 test dummy content", content_type="application/pdf")
        post_data = {
            'mes': 11,
            'anio': 2026,
            'fecha_pago': '2026-11-04',
            'metodo_pago': 'TRANSFERENCIA',
            'referencia_transaccion': 'TXN-BANK-9988',
            'notas': 'Transferencia vía ACH Banco Popular',
            'comprobante_pago': pdf_dummy
        }
        res = self.client.post(url, post_data)
        self.assertEqual(res.status_code, 302)

        liquidacion = LiquidacionPropietario.objects.filter(propietario_inmueble=prop_owner, periodo_mes=11, periodo_anio=2026).first()
        self.assertIsNotNone(liquidacion)
        self.assertEqual(liquidacion.referencia_transaccion, 'TXN-BANK-9988')
        self.assertTrue(bool(liquidacion.comprobante_pago))
        self.assertIn('comprobante_transferencia', liquidacion.comprobante_pago.name)

        # Probar que la vista reporte_propietario genera el enlace de WhatsApp
        url_rep = reverse('reporte_propietario') + f'?propietario_id={prop_owner.id}&mes=11&anio=2026'
        res_rep = self.client.get(url_rep)
        self.assertEqual(res_rep.status_code, 200)
        self.assertIn('whatsapp_liquidacion_url', res_rep.context)
        self.assertIn('8095551234', res_rep.context['whatsapp_liquidacion_url'])
        self.assertIn('Avisar por WhatsApp', res_rep.content.decode('utf-8'))

    def test_emitir_factura_saas_cliente_y_cobro_adelantado(self):
        # 1. Crear nuevo cliente B2B con suscripción activa pero fecha_proximo_pago a futuro (+60 días)
        cliente_nuevo = User.objects.create_user(username='cliente_b2b_test', email='b2b@test.com', password='password123')
        sub = SuscripcionCliente.objects.create(
            usuario=cliente_nuevo,
            plan_saas=self.plan,
            estado='ACTIVA',
            fecha_proximo_pago=date.today() + timedelta(days=60)
        )
        # Portafolio con 1 propiedad
        p = Portafolio.objects.create(nombre='Portafolio B2B', propietario=cliente_nuevo)
        Propiedad.objects.create(portafolio=p, nombre_o_numero='Apto B2B-1')

        # 2. Superadmin emite factura SaaS directa con 1 clic
        self.user1.is_superuser = True
        self.user1.save()
        self.client.login(username='propietario1', password='password123')

        url_emitir = reverse('emitir_factura_saas_cliente', args=[cliente_nuevo.id])
        res = self.client.post(url_emitir)
        self.assertEqual(res.status_code, 302)
        self.assertRedirects(res, reverse('saas_facturacion'))

        # Verificar que se creó la FacturaSaaS por adelantado
        fs = FacturaSaaS.objects.filter(usuario=cliente_nuevo).first()
        self.assertIsNotNone(fs)
        self.assertEqual(fs.estado, 'PENDIENTE')
        self.assertEqual(fs.monto_total, Decimal('10.00')) # Precio mensual del plan

        # Marcar la factura SaaS como PAGADA
        url_pagar = reverse('marcar_factura_saas_pagada', args=[fs.id])
        res_pagar = self.client.post(url_pagar)
        self.assertEqual(res_pagar.status_code, 302)
        fs.refresh_from_db()
        self.assertEqual(fs.estado, 'PAGADA')

        # Restaurar usuario
        self.user1.is_superuser = False
        self.user1.save()

    def test_formato_recibo_ingresos_sin_mora_y_con_mora(self):
        self.client.login(username='propietario1', password='password123')

        # Configurar portafolio con formato RANGO_FECHAS
        self.portafolio1.formato_concepto_factura = 'RANGO_FECHAS'
        self.portafolio1.save()

        # Asignar propietario del inmueble
        propietario_inm = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='GESTORIA TAVERAS Y ASOCIADOS S R L'
        )
        self.propiedad1.propietario_inmueble = propietario_inm
        self.propiedad1.save()

        # 1. Factura y recibo SIN mora (Pago completo)
        factura_sin_mora = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date.today(),
            fecha_vencimiento=date.today(),
            monto_base=Decimal('7500.00'),
            monto_renta=Decimal('7500.00'),
            monto_servicios=Decimal('0.00'),
            estado='PAGADA',
            concepto='PAGO DESDE EL 3 DE OCTUBRE DEL 2026 HASTA EL 3 DE NOVIEMBRE DEL 2026'
        )
        recibo_sin_mora = ReciboPago.objects.create(
            factura=factura_sin_mora,
            monto_pagado=Decimal('7500.00'),
            fecha_pago=date.today(),
            registrado_por=self.user1
        )
        recibo_sin_mora.save()

        url_recibo = reverse('imprimir_recibo', args=[recibo_sin_mora.id])
        res = self.client.get(url_recibo)
        self.assertEqual(res.status_code, 200)
        html = res.content.decode('utf-8')

        # Verificaciones para recibo SIN mora y formato rango de fechas:
        self.assertNotIn('Mes de Cobertura:', html)
        self.assertIn('Propietario:', html)
        self.assertIn('GESTORIA TAVERAS Y ASOCIADOS S R L', html)
        self.assertNotIn('(con moras)', html)
        self.assertIn('Total Cuota del Período:', html)
        self.assertIn('Monto Total Recibido:', html)
        self.assertNotIn('Descuento a Alquiler', html)
        self.assertNotIn('Aplicación de este Abono', html)

        # 2. Factura y recibo CON mora
        factura_con_mora = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date.today(),
            fecha_vencimiento=date.today(),
            monto_base=Decimal('7500.00'),
            monto_renta=Decimal('7500.00'),
            monto_servicios=Decimal('0.00'),
            estado='PAGADA',
            concepto='PAGO DESDE EL 3 DE NOVIEMBRE DEL 2026 HASTA EL 3 DE DICIEMBRE DEL 2026'
        )
        CargoMora.objects.create(
            factura=factura_con_mora,
            monto=Decimal('750.00'),
            mes_aplicado=11,
            anio_aplicado=2026
        )
        recibo_con_mora = ReciboPago.objects.create(
            factura=factura_con_mora,
            monto_pagado=Decimal('8250.00'),
            fecha_pago=date.today(),
            registrado_por=self.user1
        )
        recibo_con_mora.save()

        url_recibo_mora = reverse('imprimir_recibo', args=[recibo_con_mora.id])
        res_mora = self.client.get(url_recibo_mora)
        self.assertEqual(res_mora.status_code, 200)
        html_mora = res_mora.content.decode('utf-8')

        # Verificaciones para recibo CON mora:
        self.assertIn('Cargo por Mora:', html_mora)
        self.assertIn('Total Cuota del Período (con mora):', html_mora)
        self.assertIn('Pago a Mora:', html_mora)
        self.assertIn('Pago a Alquiler:', html_mora)

    def test_editar_portafolio_marca_blanca_con_logo(self):
        self.client.login(username='propietario1', password='password123')
        url = reverse('editar_portafolio')
        
        # Probar GET
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertIn('Configuración de Marca Blanca', res.content.decode('utf-8'))

        # Probar POST con imagen
        from io import BytesIO
        from PIL import Image
        img_io = BytesIO()
        image = Image.new('RGB', (100, 100), color='blue')
        image.save(img_io, format='JPEG')
        img_io.seek(0)
        
        logo = SimpleUploadedFile('test_logo.jpg', img_io.read(), content_type='image/jpeg')
        post_data = {
            'portafolio_id': self.portafolio1.id,
            'nombre': 'Portafolio Marca Blanca Test',
            'eslogan': 'El mejor servicio inmobiliario',
            'formato_impresion': 'A4',
            'formato_concepto_factura': 'RANGO_FECHAS',
            'config_meses_deposito': 1,
            'config_meses_adelanto': 1,
            'logo_empresa': logo
        }
        res_post = self.client.post(url, post_data)
        self.assertEqual(res_post.status_code, 302)
        
        self.portafolio1.refresh_from_db()
        self.assertEqual(self.portafolio1.nombre, 'Portafolio Marca Blanca Test')

    def test_quitar_mora_factura_admin_y_superadmin(self):
        # 1. Crear factura con mora
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date.today() - timedelta(days=20),
            fecha_vencimiento=date.today() - timedelta(days=10),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='ATRASADA',
            concepto='Alquiler Noviembre'
        )
        CargoMora.objects.create(
            factura=factura,
            monto=Decimal('1000.00'),
            mes_aplicado=date.today().month,
            anio_aplicado=date.today().year
        )
        self.assertEqual(factura.total_mora, Decimal('1000.00'))
        self.assertEqual(factura.monto_total_con_mora, Decimal('11000.00'))

        # 2. Intentar quitar mora con usuario no autorizado
        User.objects.create_user(username='ajeno', password='password123')
        self.client.login(username='ajeno', password='password123')
        url_quitar = reverse('quitar_mora_factura', args=[factura.id])
        res_ajeno = self.client.post(url_quitar)
        self.assertEqual(res_ajeno.status_code, 302)
        factura.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('1000.00'))

        # 3. Quitar mora como Administrador del Portafolio
        self.client.login(username='propietario1', password='password123')
        res_admin = self.client.post(url_quitar)
        self.assertEqual(res_admin.status_code, 302)
        factura.refresh_from_db()
        self.assertTrue(factura.mora_exonerada)
        self.assertEqual(factura.total_mora, Decimal('0.00'))
        self.assertEqual(factura.moras.count(), 0)
        self.assertEqual(factura.monto_total_con_mora, Decimal('10000.00'))

        # Verificar auditoría
        audit = AuditLog.objects.filter(modulo='Factura', descripcion__icontains='Mora condonada').first()
        self.assertIsNotNone(audit)

    def test_pago_anticipado_con_servicios_recurrentes_y_concepto_limpio(self):
        # 1. Configurar servicio recurrente en el contrato
        CargoAdicionalContrato.objects.create(
            contrato=self.contrato1,
            categoria='BASURA',
            concepto_personalizado='Basura y Mantenimiento',
            monto=Decimal('750.00'),
            activo=True
        )

        self.client.login(username='propietario1', password='password123')
        url_anticipado = reverse('registrar_pago_anticipado', args=[self.contrato1.id])
        
        # 2. Ver pantalla de adelanto (GET)
        res_get = self.client.get(url_anticipado)
        self.assertEqual(res_get.status_code, 200)
        self.assertEqual(res_get.context['monto_renta'], Decimal('10000.00'))
        self.assertEqual(res_get.context['monto_servicios'], Decimal('750.00'))
        self.assertEqual(res_get.context['monto_total_adelanto'], Decimal('10750.00'))

        # 3. Registrar el pago anticipado (POST)
        res_post = self.client.post(url_anticipado, {
            'metodo_pago': 'TRANSFERENCIA',
            'fecha_pago': date.today().strftime('%Y-%m-%d'),
            'referencia': 'TXN-ADELANTO-123'
        })
        self.assertEqual(res_post.status_code, 302)

        # 4. Verificar que la factura generada incluye el alquiler + servicios
        factura_adelanto = Factura.objects.filter(contrato=self.contrato1).order_by('-id').first()
        self.assertIsNotNone(factura_adelanto)
        self.assertEqual(factura_adelanto.estado, 'PAGADA')
        self.assertEqual(factura_adelanto.monto_renta, Decimal('10000.00'))
        self.assertEqual(factura_adelanto.monto_servicios, Decimal('750.00'))
        self.assertEqual(factura_adelanto.monto_base, Decimal('10750.00'))
        self.assertEqual(factura_adelanto.detalles_servicios.count(), 1)

        # 5. Verificar que el recibo de pago salda servicios y alquiler
        recibo = factura_adelanto.recibos.first()
        self.assertIsNotNone(recibo)
        self.assertEqual(recibo.monto_pagado, Decimal('10750.00'))
        self.assertEqual(recibo.monto_a_servicios, Decimal('750.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('10000.00'))

        # 6. Verificar que el recibo impreso no contiene "Mes de Cobertura"
        url_recibo = reverse('imprimir_recibo', args=[recibo.id])
        res_recibo = self.client.get(url_recibo)
        self.assertEqual(res_recibo.status_code, 200)
        self.assertNotIn("Mes de Cobertura:", res_recibo.content.decode('utf-8'))

    def test_smart_cloudinary_storage_resource_types(self):
        from .storage_backends import SmartCloudinaryStorage
        storage = SmartCloudinaryStorage()
        self.assertEqual(storage._get_resource_type('comprobantes/pago.pdf'), 'raw')
        self.assertEqual(storage._get_resource_type('comprobantes/pago.docx'), 'raw')
        self.assertEqual(storage._get_resource_type('fotos/fachada.png'), 'image')
        self.assertEqual(storage._get_resource_type('fotos/sala.jpg'), 'image')

    def test_smart_cloudinary_storage_longitud_y_fallback_seek(self):
        from unittest.mock import patch
        from django.core.files.base import ContentFile
        from .storage_backends import SmartCloudinaryStorage
        from .models import ruta_comprobante_pago

        storage = SmartCloudinaryStorage()

        # 1. Nombre muy largo debe acortarse <= 82 chars preservando la extensión .pdf / .jpg
        nombre_largo_pdf = (
            'comprobantes_liquidaciones/'
            'Comprobante_Transferencia_Banco_Popular_Dominicano_Propietario_Noviembre_2026_Apartamento_Principal.pdf'
        )
        acortado = storage.get_available_name(nombre_largo_pdf, max_length=100)
        self.assertLessEqual(len(acortado), 82)
        self.assertTrue(acortado.endswith('.pdf'))
        self.assertEqual(storage._get_resource_type(acortado), 'raw')

        # 2. Fallback tras leer stream en Cloudinary no debe guardar 0 bytes
        contenido = ContentFile(b'contenido_comprobante_valido_12345')
        with patch('cloudinary_storage.storage.MediaCloudinaryStorage._save', side_effect=RuntimeError('Red caída')):
            guardado = storage._save('comprobantes_pagos/test_fallback_seek.jpg', contenido)
        try:
            from django.core.files.storage import FileSystemStorage
            fs = FileSystemStorage()
            with fs.open(guardado, 'rb') as f_saved:
                self.assertEqual(f_saved.read(), b'contenido_comprobante_valido_12345')
        finally:
            from django.core.files.storage import FileSystemStorage
            FileSystemStorage().delete(guardado)

        # 3. ruta_comprobante_pago soporta fecha string y acorta rutas largas
        prop_larga = Propiedad.objects.create(
            portafolio=self.portafolio1,
            nombre_o_numero='Apartamento Penthouse Torre Vista Hermosa del Norte 402',
            estado='OCUPADO',
        )
        contrato_largo = Contrato.objects.create(
            propiedad=prop_larga,
            inquilino=self.inquilino1,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=15000,
            dia_de_pago=5,
        )
        fact_larga = Factura.objects.create(
            contrato=contrato_largo,
            fecha_emision=date(2026, 12, 1),
            fecha_vencimiento=date(2026, 12, 5),
            monto_base=15000,
        )
        rec_tmp = ReciboPago(factura=fact_larga, fecha_pago='2026-12-03', monto_pagado=15000)
        ruta = ruta_comprobante_pago(rec_tmp, 'WhatsApp Image 2026-12-03 at 11.45.20 AM Transferencia Banco.jpeg')
        self.assertIn('/2026_12/', ruta)
        self.assertTrue(ruta.endswith('.jpeg'))
        self.assertLessEqual(len(ruta), 82)

    def test_saas_diagnostico_cloudinary_web_solo_superadmin(self):
        from unittest.mock import patch

        url = reverse('saas_diagnostico_cloudinary')

        # 1. Usuario regular (no superadmin) no debe tener acceso
        self.client.login(username='propietario1', password='password123')
        resp_user = self.client.get(url)
        self.assertEqual(resp_user.status_code, 302)
        self.assertIn(reverse('dashboard'), resp_user.url)

        # 2. Superadmin accede al panel web y nunca se filtran secretos
        superadmin = User.objects.create_superuser(username='root_admin', email='root@test.com', password='password123')
        self.client.force_login(superadmin)

        with patch.dict(os.environ, {'CLOUDINARY_URL': 'cloudinary://123456:SECRETO_NO_FILTRAR@cloud_demo'}), \
             patch('cloudinary.api.ping', return_value={'status': 'ok'}), \
             patch('cloudinary.api.usage', return_value={'plan': 'Free', 'resources': 4, 'credits': {'used_percent': 0.1}}), \
             patch('cloudinary.api.resources', return_value={'resources': []}):
            resp_get = self.client.get(url)
            self.assertEqual(resp_get.status_code, 200)
            html = resp_get.content.decode('utf-8')
            self.assertIn('Diagnóstico de Almacenamiento Cloudinary', html)
            self.assertNotIn('SECRETO_NO_FILTRAR', html)
            self.assertNotIn('123456:SECRETO_NO_FILTRAR', html)

        # 3. POST ejecuta prueba controlada de subida y borrado
        with patch('cloudinary.uploader.upload', return_value={
            'public_id': 'diagnostico_temporal/ping_alquilo_test',
            'secure_url': 'https://res.cloudinary.com/cloud_demo/raw/upload/ping_alquilo_test',
        }) as mock_up, \
             patch('cloudinary.uploader.destroy', return_value={'result': 'ok'}) as mock_del, \
             patch('cloudinary.api.ping', return_value={'status': 'ok'}), \
             patch('cloudinary.api.usage', return_value={'plan': 'Free', 'resources': 4, 'credits': {'used_percent': 0.1}}), \
             patch('cloudinary.api.resources', return_value={'resources': []}):
            resp_post = self.client.post(url)
            self.assertEqual(resp_post.status_code, 200)
            self.assertTrue(mock_up.called)
            self.assertTrue(mock_del.called)
            self.assertIn('Subida y limpieza de prueba en Cloudinary completadas correctamente.', resp_post.content.decode('utf-8'))

    def test_extraer_credenciales_cloudinary_rechaza_url_sin_api_secret(self):
        from alquilo_core.settings import _extraer_credenciales_cloudinary

        self.assertIsNone(_extraer_credenciales_cloudinary(''))
        self.assertIsNone(_extraer_credenciales_cloudinary('df7iu3qdl'))
        self.assertIsNone(_extraer_credenciales_cloudinary('cloudinary://284174934694294@df7iu3qdl'))

        valida = _extraer_credenciales_cloudinary('CLOUDINARY_URL="cloudinary://111:sec222@mi_cloud"')
        self.assertIsNotNone(valida)
        self.assertEqual(valida['cloud_name'], 'mi_cloud')
        self.assertEqual(valida['api_key'], '111')
        self.assertEqual(valida['api_secret'], 'sec222')

    def test_facturacion_global_muestra_monto_con_mora_y_saldo_pendiente(self):
        self.client.login(username='propietario1', password='password123')
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('12470.00'),
            monto_renta=Decimal('12000.00'),
            monto_servicios=Decimal('470.00'),
            estado='ATRASADA',
            concepto='Renta Noviembre 2026',
        )
        CargoMora.objects.create(factura=factura, monto=Decimal('753.00'), mes_aplicado=11, anio_aplicado=2026)
        ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 11, 2), monto_pagado=Decimal('4940.00'))
        ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 11, 10), monto_pagado=Decimal('7530.00'))

        resp = self.client.get(reverse('lista_facturas_global'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('13,223.00', html)
        self.assertIn('Resta: $753.00', html)

    def test_quitar_mora_recalcula_distribucion_abonos_y_protege_liquidacion_pagada(self):
        self.portafolio1.destino_mora = 'AGENCIA'
        self.portafolio1.save(update_fields=['destino_mora'])
        prop_inm = PropietarioInmueble.objects.create(portafolio=self.portafolio1, nombre='Propietario Euris')
        self.propiedad1.propietario_inmueble = prop_inm
        self.propiedad1.save(update_fields=['propietario_inmueble'])

        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('12470.00'),
            monto_renta=Decimal('12000.00'),
            monto_servicios=Decimal('470.00'),
            estado='ATRASADA',
            concepto='Renta Noviembre 2026',
        )
        CargoMora.objects.create(factura=factura, monto=Decimal('753.00'), mes_aplicado=11, anio_aplicado=2026)

        rec1 = ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 11, 6), monto_pagado=Decimal('4940.00'))
        rec2 = ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 11, 10), monto_pagado=Decimal('7530.00'))
        self.assertEqual(rec1.monto_a_mora, Decimal('753.00'))
        self.assertEqual(rec1.monto_mora_agencia, Decimal('753.00'))
        self.assertEqual(rec1.monto_a_servicios, Decimal('470.00'))
        self.assertEqual(rec1.monto_a_renta, Decimal('3717.00'))
        self.assertEqual(rec2.monto_a_renta, Decimal('7530.00'))

        # Si existe una liquidación PAGADA del mismo mes/propietario, debe bloquear quitar mora
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=prop_inm,
            periodo_mes=11,
            periodo_anio=2026,
            estado='PAGADO',
        )
        self.client.login(username='propietario1', password='password123')
        url_quitar = reverse('quitar_mora_factura', args=[factura.id])
        self.client.post(url_quitar)
        factura.refresh_from_db()
        rec1.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('753.00'))
        self.assertEqual(rec1.monto_a_mora, Decimal('753.00'))

        # Al estar PENDIENTE, quitar mora recalcula distribución y marca factura PAGADA
        liq.estado = 'PENDIENTE'
        liq.save(update_fields=['estado'])
        self.client.post(url_quitar)
        factura.refresh_from_db()
        rec1.refresh_from_db()
        rec2.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('0.00'))
        self.assertEqual(factura.estado, 'PAGADA')
        self.assertEqual(factura.saldo_pendiente, Decimal('0.00'))
        self.assertEqual(rec1.monto_a_mora, Decimal('0.00'))
        self.assertEqual(rec1.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(rec1.monto_a_servicios, Decimal('470.00'))
        self.assertEqual(rec1.monto_a_renta, Decimal('4470.00'))
        self.assertEqual(rec2.monto_a_renta, Decimal('7530.00'))
        self.assertFalse(factura.tiene_mora_desfasada_en_recibos)

        # Caso histórico ya desfasado (mora eliminada antes del parche, pero recibo aún con monto_a_mora > 0)
        rec2.monto_a_mora = Decimal('753.00')
        rec2.monto_mora_agencia = Decimal('753.00')
        rec2.monto_a_renta = Decimal('6777.00')
        rec2.save(update_fields=['monto_a_mora', 'monto_mora_agencia', 'monto_a_renta'])
        self.assertTrue(factura.tiene_mora_desfasada_en_recibos)
        html_fg = self.client.get(reverse('lista_facturas_global')).content.decode('utf-8')
        self.assertIn('Recalcular Abonos', html_fg)
        self.client.post(url_quitar)
        rec2.refresh_from_db()
        self.assertEqual(rec2.monto_a_mora, Decimal('0.00'))
        self.assertEqual(rec2.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(rec2.monto_a_renta, Decimal('7530.00'))
        self.assertFalse(factura.tiene_mora_desfasada_en_recibos)

    def test_quitar_mora_por_mes_y_ajustar_monto(self):
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 9, 1),
            fecha_vencimiento=date(2026, 9, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='ATRASADA',
            concepto='Renta Septiembre 2026',
        )
        m_sep = CargoMora.objects.create(factura=factura, monto=Decimal('1000.00'), mes_aplicado=9, anio_aplicado=2026)
        m_oct = CargoMora.objects.create(factura=factura, monto=Decimal('1000.00'), mes_aplicado=10, anio_aplicado=2026)
        m_nov = CargoMora.objects.create(factura=factura, monto=Decimal('1000.00'), mes_aplicado=11, anio_aplicado=2026)
        self.assertEqual(factura.total_mora, Decimal('3000.00'))

        self.client.login(username='propietario1', password='password123')
        html_pago = self.client.get(reverse('registrar_pago', args=[factura.id])).content.decode('utf-8')
        self.assertIn(f'modalQuitarMora{factura.id}', html_pago)
        self.assertIn('09/2026', html_pago)
        self.assertIn('10/2026', html_pago)
        self.assertIn('11/2026', html_pago)

        url_quitar = reverse('quitar_mora_factura', args=[factura.id])

        # 1. Quitar solo un mes (09/2026)
        self.client.post(url_quitar, {'modo': 'POR_MES', 'mora_ids': [str(m_sep.id)]})
        factura.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('2000.00'))
        self.assertEqual(factura.moras.count(), 2)
        self.assertFalse(factura.mora_exonerada)
        self.assertFalse(CargoMora.objects.filter(id=m_sep.id).exists())

        # 2. Validación de monto inválido en AJUSTAR_MONTO
        self.client.post(url_quitar, {'modo': 'AJUSTAR_MONTO', 'monto_a_quitar': '0.00'})
        self.client.post(url_quitar, {'modo': 'AJUSTAR_MONTO', 'monto_a_quitar': '2500.00'})
        factura.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('2000.00'))

        # 3. Ajustar monto parcial (quitar RD$ 1,500.00 -> deja RD$ 500.00 en 11/2026)
        self.client.post(url_quitar, {'modo': 'AJUSTAR_MONTO', 'monto_a_quitar': '1500.00'})
        factura.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('500.00'))
        self.assertEqual(factura.moras.count(), 1)
        self.assertFalse(factura.mora_exonerada)
        self.assertFalse(CargoMora.objects.filter(id=m_oct.id).exists())
        m_nov.refresh_from_db()
        self.assertEqual(m_nov.monto, Decimal('500.00'))

        # 4. Quitar el restante mediante AJUSTAR_MONTO -> marca mora_exonerada=True
        self.client.post(url_quitar, {'modo': 'AJUSTAR_MONTO', 'monto_a_quitar': '500.00'})
        factura.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('0.00'))
        self.assertEqual(factura.moras.count(), 0)
        self.assertTrue(factura.mora_exonerada)

    def test_quitar_mora_parcial_recalcula_recibo_con_mora_restante(self):
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='ATRASADA',
            concepto='Renta Octubre 2026',
        )
        m_oct = CargoMora.objects.create(factura=factura, monto=Decimal('1000.00'), mes_aplicado=10, anio_aplicado=2026)
        CargoMora.objects.create(factura=factura, monto=Decimal('1000.00'), mes_aplicado=11, anio_aplicado=2026)

        rec = ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 11, 10), monto_pagado=Decimal('2500.00'))
        self.assertEqual(rec.monto_a_mora, Decimal('2000.00'))
        self.assertEqual(rec.monto_a_renta, Decimal('500.00'))

        self.client.login(username='propietario1', password='password123')
        url_quitar = reverse('quitar_mora_factura', args=[factura.id])
        self.client.post(url_quitar, {'modo': 'POR_MES', 'mora_ids': [str(m_oct.id)]})

        factura.refresh_from_db()
        rec.refresh_from_db()
        self.assertEqual(factura.total_mora, Decimal('1000.00'))
        self.assertFalse(factura.mora_exonerada)
        self.assertEqual(rec.monto_a_mora, Decimal('1000.00'))
        self.assertEqual(rec.monto_a_renta, Decimal('1500.00'))

    def test_editar_factura_superuser_permisos_moras_servicios_y_pagos(self):
        factura = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='ATRASADA',
            concepto='Renta Octubre 2026',
            mora_exonerada=True,
        )
        rec = ReciboPago.objects.create(factura=factura, fecha_pago=date(2026, 10, 10), monto_pagado=Decimal('2500.00'))
        self.assertEqual(rec.monto_a_mora, Decimal('0.00'))
        self.assertEqual(rec.monto_a_renta, Decimal('2500.00'))

        url_edit = reverse('editar_factura_superuser', args=[factura.id])

        # Usuario normal (no superuser) no puede acceder ni modificar
        self.client.login(username='propietario1', password='password123')
        resp_no = self.client.get(url_edit)
        self.assertEqual(resp_no.status_code, 302)
        self.client.post(url_edit, {'accion': 'eliminar_factura'})
        self.assertTrue(Factura.objects.filter(id=factura.id).exists())

        # Superusuario accede, restaura mora faltante, agrega servicio y edita renta
        User.objects.create_superuser(username='superadmin_test', email='super@test.com', password='password123')
        self.client.login(username='superadmin_test', password='password123')

        html_global = self.client.get(reverse('lista_facturas_global')).content.decode('utf-8')
        self.assertIn(url_edit, html_global)
        html_manual = self.client.get(reverse('crear_factura_manual')).content.decode('utf-8')
        self.assertIn(url_edit, html_manual)
        html_pago = self.client.get(reverse('registrar_pago', args=[factura.id])).content.decode('utf-8')
        self.assertIn(url_edit, html_pago)
        self.assertEqual(self.client.get(url_edit).status_code, 200)

        self.client.post(url_edit, {
            'accion': 'guardar',
            'concepto': 'Renta Octubre 2026 Corregida',
            'fecha_emision': '2026-10-01',
            'fecha_vencimiento': '2026-10-05',
            'monto_renta': '11000.00',
            'estado_factura': 'AUTO',
            'extra_categoria[]': ['AGUA'],
            'extra_concepto[]': ['Agua'],
            'extra_monto[]': ['500.00'],
            'new_mora_mes[]': ['10'],
            'new_mora_anio[]': ['2026'],
            'new_mora_monto[]': ['1000.00'],
            f'recibo_accion_{rec.id}': 'mantener',
            f'recibo_monto_{rec.id}': '2500.00',
            f'recibo_fecha_{rec.id}': '2026-10-10',
            f'recibo_metodo_{rec.id}': 'TRANSFERENCIA',
        })

        factura.refresh_from_db()
        rec.refresh_from_db()
        self.assertEqual(factura.concepto, 'Renta Octubre 2026 Corregida')
        self.assertEqual(factura.total_renta, Decimal('11000.00'))
        self.assertEqual(factura.total_servicios, Decimal('500.00'))
        self.assertEqual(factura.monto_base, Decimal('11500.00'))
        self.assertEqual(factura.total_mora, Decimal('1000.00'))
        self.assertFalse(factura.mora_exonerada)
        # Recibo redistribuido: 1000 mora, 500 servicios, 1000 renta
        self.assertEqual(rec.monto_a_mora, Decimal('1000.00'))
        self.assertEqual(rec.monto_a_servicios, Decimal('500.00'))
        self.assertEqual(rec.monto_a_renta, Decimal('1000.00'))
        self.assertTrue(AuditLog.objects.filter(modulo='Factura', accion='EDITAR', descripcion__icontains='Corregida').exists())

        # Anular el recibo desde editar_factura_superuser
        self.client.post(url_edit, {
            'accion': 'guardar',
            'concepto': factura.concepto,
            'fecha_emision': '2026-10-01',
            'fecha_vencimiento': '2026-10-05',
            'monto_renta': '11000.00',
            'estado_factura': 'AUTO',
            f'recibo_accion_{rec.id}': 'anular',
            f'recibo_monto_{rec.id}': '2500.00',
            f'recibo_fecha_{rec.id}': '2026-10-10',
            f'recibo_metodo_{rec.id}': 'TRANSFERENCIA',
        })
        rec.refresh_from_db()
        self.assertEqual(rec.estado, 'ANULADO')

        # Reactivar el recibo y luego anular la factura completa -> debe anular el recibo automáticamente
        self.client.post(url_edit, {
            'accion': 'guardar',
            'concepto': factura.concepto,
            'fecha_emision': '2026-10-01',
            'fecha_vencimiento': '2026-10-05',
            'monto_renta': '11000.00',
            'estado_factura': 'AUTO',
            f'recibo_accion_{rec.id}': 'reactivar',
            f'recibo_monto_{rec.id}': '2500.00',
            f'recibo_fecha_{rec.id}': '2026-10-10',
            f'recibo_metodo_{rec.id}': 'TRANSFERENCIA',
        })
        rec.refresh_from_db()
        self.assertEqual(rec.estado, 'ACTIVO')

        self.client.post(url_edit, {'accion': 'anular_factura'})
        factura.refresh_from_db()
        rec.refresh_from_db()
        self.assertEqual(factura.estado, 'ANULADA')
        self.assertEqual(rec.estado, 'ANULADO')

        # Eliminar factura definitivamente con registro en AuditLog
        self.client.post(url_edit, {'accion': 'eliminar_factura'})
        self.assertFalse(Factura.objects.filter(id=factura.id).exists())
        self.assertTrue(AuditLog.objects.filter(modulo='Factura', accion='ELIMINAR', descripcion__icontains=f'Factura #{factura.id}').exists())

    def test_finalizar_contrato_permite_otras_deducciones_como_dias_transcurridos(self):
        self.contrato1.monto_deposito = Decimal('10000.00')
        self.contrato1.save(update_fields=['monto_deposito'])

        self.client.login(username='propietario1', password='password123')
        url = reverse('finalizar_contrato', args=[self.contrato1.id])
        resp = self.client.post(url, {
            'monto_deduccion_facturas': '0.00',
            'monto_deduccion_danos': '1500.00',
            'monto_otras_deducciones': '2000.00',
            'concepto_otras_deducciones': '6 días transcurridos de renta',
            'fecha_liquidacion': '2026-12-03',
            'metodo_devolucion': 'TRANSFERENCIA',
            'referencia_pago': 'TX-9988',
            'detalles_danos': 'Pintura de pared',
        })
        self.assertEqual(resp.status_code, 302)

        liq = LiquidacionDepositoInquilino.objects.get(contrato=self.contrato1)
        self.assertEqual(liq.monto_deduccion_danos, Decimal('1500.00'))
        self.assertEqual(liq.monto_otras_deducciones, Decimal('2000.00'))
        self.assertEqual(liq.concepto_otras_deducciones, '6 días transcurridos de renta')
        self.assertEqual(liq.monto_neto_devuelto, Decimal('6500.00'))

        # Mantenimiento solo debe registrar el monto de daños (1,500), no los días transcurridos
        mant = MantenimientoUnidad.objects.get(propiedad=self.propiedad1)
        self.assertEqual(mant.costo, Decimal('1500.00'))

        # Acta impresa debe mostrar el concepto y monto de otras deducciones
        resp_imp = self.client.get(reverse('imprimir_liquidacion_deposito', args=[self.contrato1.id]))
        self.assertEqual(resp_imp.status_code, 200)
        html_imp = resp_imp.content.decode('utf-8')
        self.assertIn('6 días transcurridos de renta', html_imp)
        self.assertIn('2,000.00', html_imp)
        self.assertIn('6,500.00', html_imp)

    def test_finalizar_contrato_prorratea_y_anula_facturas_pendientes(self):
        self.contrato1.monto_deposito = Decimal('20000.00')
        self.contrato1.save(update_fields=['monto_deposito'])

        # Factura 1: solo usó 28 días de 30 (renta 10,000 -> 9,333.33)
        f_prorratear = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='PENDIENTE',
            concepto='Renta Noviembre 2026',
        )
        # Factura 2: generada en diciembre mientras se verificaba inmueble (no corresponde)
        f_anular = Factura.objects.create(
            contrato=self.contrato1,
            fecha_emision=date(2026, 12, 1),
            fecha_vencimiento=date(2026, 12, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            estado='PENDIENTE',
            concepto='Renta Diciembre 2026',
        )

        self.client.login(username='propietario1', password='password123')
        url = reverse('finalizar_contrato', args=[self.contrato1.id])
        resp = self.client.post(url, {
            f'accion_factura_{f_prorratear.id}': 'PRORRATEAR',
            f'dias_factura_{f_prorratear.id}': '28',
            f'monto_factura_{f_prorratear.id}': '9333.33',
            f'accion_factura_{f_anular.id}': 'ANULAR',
            'monto_deduccion_facturas': '9333.33',
            'monto_deduccion_danos': '0.00',
            'monto_otras_deducciones': '0.00',
            'fecha_liquidacion': '2026-12-03',
            'metodo_devolucion': 'TRANSFERENCIA',
        })
        self.assertEqual(resp.status_code, 302)

        f_prorratear.refresh_from_db()
        f_anular.refresh_from_db()
        liq = LiquidacionDepositoInquilino.objects.get(contrato=self.contrato1)

        self.assertEqual(f_anular.estado, 'ANULADA')
        self.assertEqual(f_prorratear.monto_base, Decimal('9333.33'))
        self.assertEqual(liq.monto_deduccion_facturas, Decimal('9333.33'))
        self.assertEqual(liq.monto_neto_devuelto, Decimal('10666.67'))

    def test_cron_excluye_portafolios_cancelados_y_mantiene_suspendidos(self):
        from django.core.management import call_command
        hoy = date.today()

        # 1. Propietario con cuenta SUSPENDIDA (debe seguir facturando y calculando moras para reactivación)
        user_suspendido = User.objects.create_user(username='suspendido_user', password='pass', email='susp@test.com')
        SuscripcionCliente.objects.create(usuario=user_suspendido, plan_saas=self.plan, estado='SUSPENDIDA')
        portafolio_susp = Portafolio.objects.create(nombre='Portafolio Suspendido', propietario=user_suspendido)
        prop_susp = Propiedad.objects.create(portafolio=portafolio_susp, nombre_o_numero='Apt Susp-1', estado='OCUPADO')
        inq_susp = Inquilino.objects.create(nombre='Inquilino Susp', telefono='809-111-2222')
        contrato_susp = Contrato.objects.create(
            propiedad=prop_susp,
            inquilino=inq_susp,
            fecha_inicio=hoy - timedelta(days=60),
            monto_renta=Decimal('15000.00'),
            dia_de_pago=hoy.day,
            activo=True,
            porcentaje_mora=Decimal('10.00')
        )
        factura_vieja_susp = Factura.objects.create(
            contrato=contrato_susp,
            fecha_emision=hoy - timedelta(days=40),
            fecha_vencimiento=hoy - timedelta(days=20),
            monto_base=Decimal('15000.00'),
            monto_renta=Decimal('15000.00'),
            concepto='Factura Vencida Cuenta Suspendida',
            estado='PENDIENTE'
        )

        # 2. Propietario con cuenta CANCELADA (debe dejar de procesar facturas y moras)
        user_cancelado = User.objects.create_user(username='cancelado_user', password='pass', email='canc@test.com')
        SuscripcionCliente.objects.create(usuario=user_cancelado, plan_saas=self.plan, estado='CANCELADA')
        portafolio_canc = Portafolio.objects.create(nombre='Portafolio Cancelado', propietario=user_cancelado)
        prop_canc = Propiedad.objects.create(portafolio=portafolio_canc, nombre_o_numero='Apt Canc-1', estado='OCUPADO')
        inq_canc = Inquilino.objects.create(nombre='Inquilino Canc', telefono='809-333-4444')
        contrato_canc = Contrato.objects.create(
            propiedad=prop_canc,
            inquilino=inq_canc,
            fecha_inicio=hoy - timedelta(days=60),
            monto_renta=Decimal('18000.00'),
            dia_de_pago=hoy.day,
            activo=True,
            porcentaje_mora=Decimal('10.00')
        )
        factura_vieja_canc = Factura.objects.create(
            contrato=contrato_canc,
            fecha_emision=hoy - timedelta(days=40),
            fecha_vencimiento=hoy - timedelta(days=20),
            monto_base=Decimal('18000.00'),
            monto_renta=Decimal('18000.00'),
            concepto='Factura Vencida Cuenta Cancelada',
            estado='PENDIENTE'
        )

        # Ejecutamos el cron de facturación diaria
        call_command('facturar_saas_diario')

        # Cuentas SUSPENDIDAS: SÍ generan factura del mes y aplican mora
        facturas_mes_susp = Factura.objects.filter(
            contrato=contrato_susp, fecha_emision__year=hoy.year, fecha_emision__month=hoy.month
        )
        self.assertEqual(facturas_mes_susp.count(), 1)
        self.assertEqual(factura_vieja_susp.moras.count(), 1)

        # Cuentas CANCELADAS: NO generan facturas del mes ni aplican mora
        facturas_mes_canc = Factura.objects.filter(
            contrato=contrato_canc, fecha_emision__year=hoy.year, fecha_emision__month=hoy.month
        )
        self.assertEqual(facturas_mes_canc.count(), 0)
        self.assertEqual(factura_vieja_canc.moras.count(), 0)

    def test_generar_facturas_masivas_excluye_portafolios_cancelados(self):
        hoy = date.today()
        # Propietario cancelado
        user_canc = User.objects.create_user(username='super_canc', password='pass', email='scanc@test.com')
        SuscripcionCliente.objects.create(usuario=user_canc, plan_saas=self.plan, estado='CANCELADA')
        port_canc = Portafolio.objects.create(nombre='Portafolio Manual Canc', propietario=user_canc)
        prop_canc = Propiedad.objects.create(portafolio=port_canc, nombre_o_numero='Apt Man-Canc', estado='OCUPADO')
        inq_canc = Inquilino.objects.create(nombre='Inquilino Man Canc', telefono='809-555-0002')
        contrato_canc = Contrato.objects.create(
            propiedad=prop_canc,
            inquilino=inq_canc,
            fecha_inicio=hoy - timedelta(days=30),
            monto_renta=Decimal('20000.00'),
            dia_de_pago=hoy.day,
            activo=True
        )

        # Propietario suspendido (debe incluirse en facturación)
        user_susp = User.objects.create_user(username='super_susp', password='pass', email='ssusp@test.com')
        SuscripcionCliente.objects.create(usuario=user_susp, plan_saas=self.plan, estado='SUSPENDIDA')
        port_susp = Portafolio.objects.create(nombre='Portafolio Manual Susp', propietario=user_susp)
        prop_susp = Propiedad.objects.create(portafolio=port_susp, nombre_o_numero='Apt Man-Susp', estado='OCUPADO')
        inq_susp = Inquilino.objects.create(nombre='Inquilino Man Susp', telefono='809-555-0003')
        contrato_susp = Contrato.objects.create(
            propiedad=prop_susp,
            inquilino=inq_susp,
            fecha_inicio=hoy - timedelta(days=30),
            monto_renta=Decimal('25000.00'),
            dia_de_pago=hoy.day,
            activo=True
        )

        # Iniciar sesión como superuser
        superuser = User.objects.create_superuser(username='superadmin_cron', password='adminpassword', email='admin_cron@test.com')
        self.client.login(username='superadmin_cron', password='adminpassword')

        url = reverse('generar_facturas_masivas')
        res = self.client.get(url)
        self.assertEqual(res.status_code, 302)

        # No debe haberse generado factura para el contrato cancelado
        facturas_canc = Factura.objects.filter(
            contrato=contrato_canc,
            fecha_emision__year=hoy.year,
            fecha_emision__month=hoy.month
        )
        self.assertEqual(facturas_canc.count(), 0)

        # Sí debe haberse generado factura para el contrato suspendido
        facturas_susp = Factura.objects.filter(
            contrato=contrato_susp,
            fecha_emision__year=hoy.year,
            fecha_emision__month=hoy.month
        )
        self.assertEqual(facturas_susp.count(), 1)

    def test_registrar_gasto_itbis_calculo_y_validacion_cero(self):
        self.client.login(username='propietario1', password='password123')
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario ITBIS Test'
        )

        url = reverse('registrar_gasto_general')
        
        # 1. Intentar registrar ITBIS con monto 0.00 -> Debe rechazarlo
        post_data_cero = {
            'next': 'reporte_propietario',
            'propietario_inmueble': prop_owner.id,
            'categoria': 'ITBIS_18',
            'concepto': 'Impuesto ITBIS',
            'monto': '0.00',
            'base_imponible_itbis': '0.00',
            'fecha': '2026-11-12'
        }
        res_cero = self.client.post(url, post_data_cero)
        self.assertEqual(res_cero.status_code, 302)
        self.assertEqual(GastoGeneralPropietario.objects.filter(propietario_inmueble=prop_owner).count(), 0)

        # 2. Registrar ITBIS suministrando base de alquiler de 50,000 -> Debe calcular 18% = 9,000
        post_data_base = {
            'next': 'reporte_propietario',
            'propietario_inmueble': prop_owner.id,
            'categoria': 'ITBIS_18',
            'concepto': 'Impuesto ITBIS (18%) - Noviembre 2026',
            'monto': '50000.00', # Simula que el usuario digitó la base en la casilla monto
            'base_imponible_itbis': '50000.00',
            'fecha': '2026-11-12',
            'mes': '11',
            'anio': '2026'
        }
        res_base = self.client.post(url, post_data_base)
        self.assertEqual(res_base.status_code, 302)
        gasto_creado = GastoGeneralPropietario.objects.filter(propietario_inmueble=prop_owner).first()
        self.assertIsNotNone(gasto_creado)
        self.assertEqual(gasto_creado.monto, Decimal('9000.00'))

    def test_eliminar_gasto_general_desde_reporte_propietario(self):
        self.client.login(username='propietario1', password='password123')
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Eliminar Test'
        )
        gasto = GastoGeneralPropietario.objects.create(
            portafolio=self.portafolio1,
            propietario_inmueble=prop_owner,
            concepto='Gasto Temporal por Error',
            categoria='OTRO',
            monto=Decimal('500.00'),
            fecha=date.today()
        )

        url_del = reverse('eliminar_gasto_general', args=[gasto.id])
        res = self.client.post(url_del, {
            'next': 'reporte_propietario',
            'propietario_id': prop_owner.id,
            'mes': '11',
            'anio': '2026'
        })
        self.assertEqual(res.status_code, 302)
        self.assertIn('/reportes/propietario/', res.url)
        self.assertFalse(GastoGeneralPropietario.objects.filter(id=gasto.id).exists())

    def test_bloquear_eliminar_gasto_general_en_mes_liquidado(self):
        self.client.login(username='propietario1', password='password123')
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Liquidado Test'
        )
        gasto = GastoGeneralPropietario.objects.create(
            portafolio=self.portafolio1,
            propietario_inmueble=prop_owner,
            concepto='Gasto En Mes Cerrado',
            categoria='OTRO',
            monto=Decimal('750.00'),
            fecha=date(2026, 11, 5)
        )
        # Liquidación registrada para este mes y año
        LiquidacionPropietario.objects.create(
            propietario_inmueble=prop_owner,
            periodo_mes=11,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('20000.00'),
            monto_neto_pagado=Decimal('18000.00'),
            estado='PAGADO'
        )

        url_del = reverse('eliminar_gasto_general', args=[gasto.id])
        res = self.client.post(url_del, {
            'next': 'reporte_propietario',
            'propietario_id': prop_owner.id,
            'mes': '11',
            'anio': '2026'
        })
        self.assertEqual(res.status_code, 302)
        # El gasto NO debe haberse eliminado
        self.assertTrue(GastoGeneralPropietario.objects.filter(id=gasto.id).exists())

        # Verificar que en el reporte se muestre el candado de Liquidado y no el botón 🗑️
        url_reporte = f"{reverse('reporte_propietario')}?propietario_id={prop_owner.id}&mes=11&anio=2026"
        res_reporte = self.client.get(url_reporte)
        self.assertEqual(res_reporte.status_code, 200)
        content = res_reporte.content.decode('utf-8')
        self.assertIn('🔒 Liquidado', content)
        self.assertNotIn(f"action=\"/gastos-generales/eliminar/{gasto.id}/\"", content)

    def test_concepto_pago_visible_en_reporte_e_impresion_liquidacion(self):
        self.client.login(username='propietario1', password='password123')
        prop_owner = PropietarioInmueble.objects.create(
            portafolio=self.portafolio1,
            nombre='Propietario Conceptos Test'
        )
        prop = Propiedad.objects.create(
            portafolio=self.portafolio1,
            propietario_inmueble=prop_owner,
            nombre_o_numero='Apto 502 Vista',
            estado='OCUPADO'
        )
        inquilino = Inquilino.objects.create(
            nombre='Carlos Inquilino Concepto'
        )
        contrato = Contrato.objects.create(
            propiedad=prop,
            inquilino=inquilino,
            monto_renta=Decimal('18000.00'),
            dia_de_pago=5,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2027, 1, 1),
            activo=True
        )
        factura = Factura.objects.create(
            contrato=contrato,
            monto_base=Decimal('18000.00'),
            monto_renta=Decimal('18000.00'),
            concepto='Alquiler Departamento 502 - Noviembre 2026',
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            estado='PAGADA'
        )
        ReciboPago.objects.create(
            factura=factura,
            fecha_pago=date(2026, 11, 3),
            monto_pagado=Decimal('18000.00'),
            monto_a_renta=Decimal('18000.00'),
            metodo_pago='TRANSFERENCIA'
        )

        # 1. Verificar en reporte_propietario (web)
        url_reporte = f"{reverse('reporte_propietario')}?propietario_id={prop_owner.id}&mes=11&anio=2026"
        res_rep = self.client.get(url_reporte)
        self.assertEqual(res_rep.status_code, 200)
        content_rep = res_rep.content.decode('utf-8')
        self.assertIn('Alquiler Departamento 502 - Noviembre 2026', content_rep)
        self.assertIn(f"#{factura.id}", content_rep)

        # 2. Verificar en imprimir_liquidacion_propietario (PDF/Impresión)
        url_print = f"{reverse('imprimir_liquidacion_propietario', args=[prop_owner.id])}?mes=11&anio=2026"
        res_print = self.client.get(url_print)
        self.assertEqual(res_print.status_code, 200)
        content_print = res_print.content.decode('utf-8')
        self.assertIn('Alquiler Departamento 502 - Noviembre 2026', content_print)
        self.assertIn(f"Factura #{factura.id}", content_print)
        self.assertIn(self.portafolio1.nombre, content_print)
        self.assertNotIn('Gestión Alquilo', content_print)


class WhatsAppFase1Tests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.user_a = User.objects.create_user(username='agencia_a', password='password123')
        self.user_b = User.objects.create_user(username='agencia_b', password='password123')

        self.plan = PlanSaaS.objects.create(nombre='Plan Pro', precio_mensual=10.00, limite_propiedades=100, activo=True)
        SuscripcionCliente.objects.create(usuario=self.user_a, plan_saas=self.plan, estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.user_b, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio_a = Portafolio.objects.create(nombre='Inmobiliaria A', propietario=self.user_a)
        self.portafolio_b = Portafolio.objects.create(nombre='Inmobiliaria B', propietario=self.user_b)

        self.propiedad_a = Propiedad.objects.create(portafolio=self.portafolio_a, nombre_o_numero='Suite 101', estado='ALQUILADA')
        self.propiedad_b = Propiedad.objects.create(portafolio=self.portafolio_b, nombre_o_numero='Suite 202', estado='ALQUILADA')

        self.inquilino_a = Inquilino.objects.create(
            nombre='Carlos Perez',
            telefono='(809) 555-1234',
            correo='carlos@test.com',
            creado_por=self.user_a
        )
        self.inquilino_b = Inquilino.objects.create(
            nombre='Maria Gomez',
            telefono='829 888 9999',
            correo='maria@test.com',
            creado_por=self.user_b
        )
        self.inquilino_sin_tel = Inquilino.objects.create(
            nombre='Sin Telefono',
            telefono='',
            correo='sintel@test.com',
            creado_por=self.user_a
        )

        self.contrato_a = Contrato.objects.create(
            propiedad=self.propiedad_a,
            inquilino=self.inquilino_a,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=15000.00,
            dia_de_pago=5,
            activo=True
        )
        self.contrato_sin_tel = Contrato.objects.create(
            propiedad=self.propiedad_a,
            inquilino=self.inquilino_sin_tel,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=12000.00,
            dia_de_pago=5,
            activo=True
        )

        self.factura_a = Factura.objects.create(
            contrato=self.contrato_a,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('15000.00'),
            monto_renta=Decimal('15000.00'),
            concepto='Alquiler Noviembre 2026',
            estado='PENDIENTE'
        )
        self.factura_sin_tel = Factura.objects.create(
            contrato=self.contrato_sin_tel,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('12000.00'),
            monto_renta=Decimal('12000.00'),
            concepto='Alquiler Sin Tel Noviembre 2026',
            estado='PENDIENTE'
        )

        self.recibo_a = ReciboPago.objects.create(
            factura=self.factura_a,
            fecha_pago=date(2026, 11, 3),
            monto_pagado=Decimal('5000.00'),
            metodo_pago='TRANSFERENCIA',
            registrado_por=self.user_a
        )

        self.client = Client()

    def test_normalizar_telefono(self):
        from .whatsapp_links import normalizar_telefono

        # Formatos RD 809 / 829 / 849
        self.assertEqual(normalizar_telefono('809-555-1234'), '18095551234')
        self.assertEqual(normalizar_telefono('(829) 702-0221'), '18297020221')
        self.assertEqual(normalizar_telefono('849 999 8888'), '18499998888')
        self.assertEqual(normalizar_telefono('8091234567'), '18091234567')

        # Con +1 y 1 inicial
        self.assertEqual(normalizar_telefono('+1 (809) 123-4567'), '18091234567')
        self.assertEqual(normalizar_telefono('+18295551234'), '18295551234')
        self.assertEqual(normalizar_telefono('18091234567'), '18091234567')

        # Internacionales con código de país respetado
        self.assertEqual(normalizar_telefono('+34 600 123 456'), '34600123456')
        self.assertEqual(normalizar_telefono('0018091234567'), '18091234567')

        # Casos inválidos
        self.assertIsNone(normalizar_telefono('12345'))
        self.assertIsNone(normalizar_telefono('809'))
        self.assertIsNone(normalizar_telefono(''))
        self.assertIsNone(normalizar_telefono('   '))
        self.assertIsNone(normalizar_telefono(None))
        self.assertIsNone(normalizar_telefono('abc-def-ghij'))

    def test_construir_enlace_codificacion_utf8_y_emojis(self):
        from .whatsapp_links import construir_enlace
        import urllib.parse

        mensaje = "¡Hola Carlos! 🏡 Tu recibo #10 está listo. Saludos y bendiciones. 🙏\nLínea 2."
        enlace = construir_enlace('809-555-1234', mensaje)
        self.assertIsNotNone(enlace)
        self.assertTrue(enlace.startswith('https://wa.me/18095551234?text='))
        
        # Verificar que el mensaje codificado decodifique exactamente igual
        query = enlace.split('?text=')[1]
        decoded = urllib.parse.unquote(query)
        self.assertEqual(decoded, mensaje)

        # Fallos seguros
        self.assertIsNone(construir_enlace('123', mensaje))
        self.assertIsNone(construir_enlace('8095551234', ''))
        self.assertIsNone(construir_enlace(None, mensaje))

    def test_plantilla_whatsapp_personalizada_y_validacion(self):
        from django.core.exceptions import ValidationError
        from .models import PlantillaWhatsApp
        from .whatsapp_links import generar_mensaje_whatsapp

        # Plantilla válida
        plantilla = PlantillaWhatsApp(
            portafolio=self.portafolio_a,
            tipo='RECORDATORIO',
            texto="Hola {inquilino}, de parte de {agencia}. Tu renta de {inmueble} es de RD$ {monto}."
        )
        plantilla.clean()
        plantilla.save()

        msg = generar_mensaje_whatsapp('RECORDATORIO', factura=self.factura_a)
        self.assertIn('Hola Carlos Perez', msg)
        self.assertIn('Inmobiliaria A', msg)
        self.assertIn('Suite 101', msg)

        # Plantilla inválida con variables no permitidas
        plantilla_invalida = PlantillaWhatsApp(
            portafolio=self.portafolio_a,
            tipo='MORA',
            texto="Estimado {inquilino}, variable {no_permitida} incorrecta."
        )
        with self.assertRaises(ValidationError):
            plantilla_invalida.clean()

    def test_mensaje_por_defecto_formato_alquiler(self):
        from .whatsapp_links import generar_mensaje_whatsapp
        from .models import CargoMora

        # Configurar factura con mora y concepto de rango
        CargoMora.objects.create(
            factura=self.factura_a,
            monto=Decimal('1150.00'),
            mes_aplicado=10,
            anio_aplicado=2026,
            fecha_aplicacion=date(2026, 11, 6)
        )
        self.factura_a.concepto = "PAGO DESDE EL 1 DE SEPTIEMBRE DEL 2026 HASTA EL 1 DE OCTUBRE DEL 2026"
        self.factura_a.fecha_vencimiento = date(2026, 10, 6)
        self.factura_a.save()

        msg = generar_mensaje_whatsapp('MORA', factura=self.factura_a)
        self.assertIn("Estimado/a Carlos Perez:", msg)
        self.assertIn("Le saludamos de Inmobiliaria A.", msg)
        self.assertIn("Le informamos que el pago de su alquiler correspondiente al período del 1 de septiembre al 1 de octubre de 2026 venció el 6 de octubre de 2026.", msg)
        self.assertIn("Balance pendiente: RD$ ", msg)
        self.assertIn("(incluye RD$ 1,150.00 por cargo de mora)", msg)
        self.assertIn("Ref. Suite 101", msg)
        self.assertIn("Quedamos a su orden.", msg)
        self.assertNotIn("factura", msg.lower())

    def test_token_recibo_publico_seguridad(self):
        from .whatsapp_links import generar_token_recibo, validar_token_recibo

        token = generar_token_recibo(self.recibo_a.id)
        self.assertEqual(validar_token_recibo(token), self.recibo_a.id)

        # Token manipulado
        self.assertIsNone(validar_token_recibo(token + 'tampered'))

        # Token expirado (simulado con max_age_seconds=-1)
        self.assertIsNone(validar_token_recibo(token, max_age_seconds=-1))

        # Cliente anónimo (sin login) puede acceder a ver_recibo_publico con token válido
        anon_client = Client()
        url_publico = reverse('ver_recibo_publico', kwargs={'token': token})
        res = anon_client.get(url_publico)
        self.assertEqual(res.status_code, 200)
        self.assertIn('Carlos Perez', res.content.decode('utf-8'))

        # Token inválido da 404
        res_bad = anon_client.get(reverse('ver_recibo_publico', kwargs={'token': 'token-falso'}))
        self.assertEqual(res_bad.status_code, 404)

    def test_enviar_whatsapp_factura_y_recibo_con_auditlog(self):
        self.client.login(username='agencia_a', password='password123')

        # 1. Factura
        url_wa_factura = reverse('enviar_whatsapp_factura', args=[self.factura_a.id, 'RECORDATORIO'])
        res_factura = self.client.get(url_wa_factura)
        self.assertEqual(res_factura.status_code, 302)
        self.assertTrue(res_factura['Location'].startswith('https://wa.me/18095551234?text='))

        # Verificar que se registró en AuditLog
        log_factura = AuditLog.objects.filter(modulo='WhatsApp', accion='ENVIAR', usuario=self.user_a).first()
        self.assertIsNotNone(log_factura)
        self.assertIn(self.inquilino_a.nombre, log_factura.descripcion)
        self.assertIn('RECORDATORIO', log_factura.descripcion)

        # 2. Recibo
        url_wa_recibo = reverse('enviar_whatsapp_recibo', args=[self.recibo_a.id])
        res_recibo = self.client.get(url_wa_recibo)
        self.assertEqual(res_recibo.status_code, 302)
        self.assertTrue(res_recibo['Location'].startswith('https://wa.me/18095551234?text='))
        self.assertIn('recibo%2Fpublico', res_recibo['Location'])

        log_recibo = AuditLog.objects.filter(modulo='WhatsApp', accion='ENVIAR', usuario=self.user_a).order_by('-id').first()
        self.assertIsNotNone(log_recibo)
        self.assertIn('RECIBO', log_recibo.descripcion)

    def test_aislamiento_multitenant_whatsapp(self):
        # Usuario de Agencia B intenta acceder a factura y recibo de Agencia A
        self.client.login(username='agencia_b', password='password123')

        url_factura_ajena = reverse('enviar_whatsapp_factura', args=[self.factura_a.id, 'RECORDATORIO'])
        res_factura = self.client.get(url_factura_ajena)
        self.assertEqual(res_factura.status_code, 404)

        url_recibo_ajeno = reverse('enviar_whatsapp_recibo', args=[self.recibo_a.id])
        res_recibo = self.client.get(url_recibo_ajeno)
        self.assertEqual(res_recibo.status_code, 404)

    def test_botones_whatsapp_deshabilitados_sin_telefono(self):
        self.client.login(username='agencia_a', password='password123')

        # Facturación global: factura con teléfono válido tiene enlace activo, sin teléfono tiene disabled
        res_fac = self.client.get(reverse('lista_facturas_global'))
        self.assertEqual(res_fac.status_code, 200)
        html_fac = res_fac.content.decode('utf-8')
        self.assertIn(f"factura/{self.factura_a.id}/whatsapp/RECORDATORIO/", html_fac)
        self.assertIn("El inquilino no tiene un teléfono válido registrado para WhatsApp", html_fac)

        # Confirmación de pago para recibo sin teléfono
        recibo_sin_tel = ReciboPago.objects.create(
            factura=self.factura_sin_tel,
            fecha_pago=date(2026, 11, 3),
            monto_pagado=Decimal('2000.00'),
            metodo_pago='EFECTIVO',
            registrado_por=self.user_a
        )

class CobroYBalancesTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.user = User.objects.create_user(username='admin_cobro', password='password123')
        self.plan = PlanSaaS.objects.create(nombre='Plan Pro Cobro', precio_mensual=10.00, limite_propiedades=100, activo=True)
        SuscripcionCliente.objects.create(usuario=self.user, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio = Portafolio.objects.create(nombre='Portafolio Cobro', propietario=self.user)
        self.propiedad = Propiedad.objects.create(
            portafolio=self.portafolio,
            nombre_o_numero='Unidad 101',
            precio_alquiler_sugerido=Decimal('8250.00')
        )
        self.inquilino = Inquilino.objects.create(
            nombre='Carlos Mora',
            telefono='809-555-0101',
            creado_por=self.user
        )
        self.contrato = Contrato.objects.create(
            propiedad=self.propiedad,
            inquilino=self.inquilino,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('8250.00'),
            monto_deposito=Decimal('16500.00'),
            monto_adelanto=Decimal('0.00'),
            dia_de_pago=1,
            activo=True
        )

    def test_propiedades_contrato_deuda_y_proxima_factura(self):
        # 1. Sin facturas: al día
        self.assertFalse(self.contrato.tiene_alquiler_pendiente)
        self.assertIsNone(self.contrato.proxima_factura_pendiente)
        self.assertEqual(self.contrato.total_deuda_pendiente, Decimal('0.00'))

        # 2. Dos facturas pendientes (mes 1 y mes 2)
        f1 = Factura.objects.create(
            contrato=self.contrato,
            monto_base=Decimal('8250.00'),
            monto_renta=Decimal('8250.00'),
            concepto='Alquiler Enero 2026',
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 1, 5),
            estado='ATRASADA'
        )
        f2 = Factura.objects.create(
            contrato=self.contrato,
            monto_base=Decimal('8250.00'),
            monto_renta=Decimal('8250.00'),
            concepto='Alquiler Febrero 2026',
            fecha_emision=date(2026, 2, 1),
            fecha_vencimiento=date(2026, 2, 5),
            estado='PENDIENTE'
        )

        self.assertTrue(self.contrato.tiene_alquiler_pendiente)
        self.assertEqual(self.contrato.proxima_factura_pendiente.id, f1.id)
        self.assertEqual(self.contrato.total_deuda_pendiente, Decimal('16500.00'))

        # 3. Abono parcial de 7,960 a f1 -> saldo f1 = 290
        ReciboPago.objects.create(
            factura=f1,
            monto_pagado=Decimal('7960.00'),
            fecha_pago=date(2026, 1, 10),
            metodo_pago='TRANSFERENCIA',
            registrado_por=self.user
        )
        # Refrescar y validar
        self.assertTrue(self.contrato.tiene_alquiler_pendiente)
        # La más antigua sigue siendo f1 porque aún resta 290
        self.assertEqual(self.contrato.proxima_factura_pendiente.id, f1.id)
        self.assertEqual(self.contrato.total_deuda_pendiente, Decimal('8540.00'))

        # 4. Pago del restante de f1 (290)
        ReciboPago.objects.create(
            factura=f1,
            monto_pagado=Decimal('290.00'),
            fecha_pago=date(2026, 1, 15),
            metodo_pago='EFECTIVO',
            registrado_por=self.user
        )
        f1.estado = 'PAGADA'
        f1.save()

        # Ahora la próxima factura pendiente es f2
        self.assertTrue(self.contrato.tiene_alquiler_pendiente)
        self.assertEqual(self.contrato.proxima_factura_pendiente.id, f2.id)
        self.assertEqual(self.contrato.total_deuda_pendiente, Decimal('8250.00'))

        # 5. Pago de f2 completa
        ReciboPago.objects.create(
            factura=f2,
            monto_pagado=Decimal('8250.00'),
            fecha_pago=date(2026, 2, 5),
            metodo_pago='TRANSFERENCIA',
            registrado_por=self.user
        )
        f2.estado = 'PAGADA'
        f2.save()

        self.assertFalse(self.contrato.tiene_alquiler_pendiente)
        self.assertIsNone(self.contrato.proxima_factura_pendiente)
        self.assertEqual(self.contrato.total_deuda_pendiente, Decimal('0.00'))

    def test_vistas_detalle_inquilino_y_propiedad_botones_y_balances(self):
        self.client.login(username='admin_cobro', password='password123')

        # Factura pendiente creada
        f1 = Factura.objects.create(
            contrato=self.contrato,
            monto_base=Decimal('8250.00'),
            monto_renta=Decimal('8250.00'),
            concepto='Alquiler Enero 2026',
            fecha_emision=date(2026, 1, 1),
            fecha_vencimiento=date(2026, 1, 5),
            estado='PENDIENTE'
        )

        # 1. En Detalle Inquilino con deuda
        res_inq = self.client.get(reverse('detalle_inquilino', args=[self.inquilino.id]))
        self.assertEqual(res_inq.status_code, 200)
        html_inq = res_inq.content.decode('utf-8')
        self.assertIn("Total Adeudado: RD$8,250.00", html_inq)
        self.assertIn(reverse('registrar_pago', args=[f1.id]), html_inq)
        self.assertIn("Cobrar", html_inq)

        # 2. En Detalle Propiedad con deuda
        res_prop = self.client.get(reverse('detalle_propiedad', args=[self.propiedad.id]))
        self.assertEqual(res_prop.status_code, 200)
        html_prop = res_prop.content.decode('utf-8')
        self.assertIn("Total Adeudado: RD$8,250.00", html_prop)
        self.assertIn(reverse('registrar_pago', args=[f1.id]), html_prop)

        # 3. Marcar factura como pagada y verificar estado "Al Día" y botón deshabilitado
        f1.estado = 'PAGADA'
        f1.save()
        ReciboPago.objects.create(
            factura=f1,
            monto_pagado=Decimal('8250.00'),
            fecha_pago=date(2026, 1, 5),
            metodo_pago='EFECTIVO',
            registrado_por=self.user
        )

        res_inq_pago = self.client.get(reverse('detalle_inquilino', args=[self.inquilino.id]))
        self.assertEqual(res_inq_pago.status_code, 200)
        html_inq_pago = res_inq_pago.content.decode('utf-8')
        self.assertIn("Al Día", html_inq_pago)
        self.assertIn("disabled", html_inq_pago)

        res_prop_pago = self.client.get(reverse('detalle_propiedad', args=[self.propiedad.id]))
        self.assertEqual(res_prop_pago.status_code, 200)
        html_prop_pago = res_prop_pago.content.decode('utf-8')
        self.assertIn("Al Día", html_prop_pago)
        self.assertIn("disabled", html_prop_pago)


class AntiSpamRegistroTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None
        self.plan = PlanSaaS.objects.create(nombre='Plan Trial Spam', precio_mensual=10.00, limite_propiedades=100, activo=True)

    def test_es_correo_desechable(self):
        from .antispam import es_correo_desechable
        self.assertTrue(es_correo_desechable('hqlxvsoy@immenseignite.info'))
        self.assertTrue(es_correo_desechable('fake@mailinator.com'))
        self.assertTrue(es_correo_desechable('spam@tempmail.com'))
        self.assertTrue(es_correo_desechable('invalid-email'))
        self.assertFalse(es_correo_desechable('propietario@gmail.com'))
        self.assertFalse(es_correo_desechable('contacto@realty.com.do'))
        self.assertFalse(es_correo_desechable('admin@inmobiliaria.es'))

    def test_es_nombre_plausible(self):
        from .antispam import es_nombre_plausible
        # Casos reales del bot spam
        self.assertFalse(es_nombre_plausible('dvlfkmzzmw'))
        self.assertFalse(es_nombre_plausible('jjlljgnlrs'))
        self.assertFalse(es_nombre_plausible(''))
        self.assertFalse(es_nombre_plausible('a'))
        # Nombres humanos válidos
        self.assertTrue(es_nombre_plausible('Carlos'))
        self.assertTrue(es_nombre_plausible('María'))
        self.assertTrue(es_nombre_plausible('Rodríguez'))
        self.assertTrue(es_nombre_plausible('John'))
        self.assertTrue(es_nombre_plausible('Ng'))

    def test_validar_telefono_registro(self):
        from .antispam import validar_telefono_registro
        # Caso real del bot spam: +1-019-849-2980 (código de área 019 inválido)
        ok, msg = validar_telefono_registro('+1-019-849-2980')
        self.assertFalse(ok)
        self.assertIn('019', msg)

        # Repetidos o inválidos
        ok, _ = validar_telefono_registro('1111111111')
        self.assertFalse(ok)
        ok, _ = validar_telefono_registro('123')
        self.assertFalse(ok)

        # Válidos de República Dominicana y formato internacional
        ok, _ = validar_telefono_registro('809-555-1234')
        self.assertTrue(ok)
        ok, _ = validar_telefono_registro('+1 (829) 555-6789')
        self.assertTrue(ok)
        ok, _ = validar_telefono_registro('8493532097')
        self.assertTrue(ok)

    def test_registro_publico_trampa_honeypot_descarta_bot(self):
        url = reverse('registro_publico')
        conteo_inicial = User.objects.count()

        # Bot que llena el campo trampa
        data_bot = {
            'first_name': 'Carlos',
            'last_name': 'Mendoza',
            'email': 'carlos@realtyrd.com',
            'password': 'password123',
            'nombre_portafolio': 'Realty RD',
            'telefono': '809-555-4321',
            'empresa_confirmacion': 'Soy un bot completando todo',
        }
        res = self.client.post(url, data_bot)
        # Redirige silenciosamente sin crear usuario ni portafolio
        self.assertEqual(res.status_code, 302)
        self.assertEqual(User.objects.count(), conteo_inicial)

    def test_registro_publico_rechaza_datos_falsos_del_bot(self):
        url = reverse('registro_publico')
        conteo_inicial = User.objects.count()

        # Payload exacto del bot reportado por el usuario
        data_bot = {
            'first_name': 'dvlfkmzzmw',
            'last_name': 'jjlljgnlrs',
            'email': 'hqlxvsoy@immenseignite.info',
            'password': 'password123',
            'nombre_portafolio': 'Spam Portfolio',
            'telefono': '+1-019-849-2980',
        }
        res = self.client.post(url, data_bot)
        self.assertEqual(res.status_code, 200)
        self.assertIn('message', res.context)
        self.assertEqual(User.objects.count(), conteo_inicial)

    def test_registro_publico_exitoso_con_datos_validos(self):
        url = reverse('registro_publico')
        data_humano = {
            'first_name': 'Alejandro',
            'last_name': 'Peña',
            'email': 'alejandro.pena@miempresa.com.do',
            'password': 'password123',
            'nombre_portafolio': 'Inversiones Peña',
            'telefono': '809-555-9876',
        }
        res = self.client.post(url, data_humano)
        self.assertEqual(res.status_code, 302)
        self.assertTrue(User.objects.filter(email='alejandro.pena@miempresa.com.do').exists())
        self.assertTrue(Portafolio.objects.filter(nombre='Inversiones Peña').exists())


class PrevencionPagosDuplicadosTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.user_a = User.objects.create_user(username='agencia_alquilo_a', password='password123')
        self.user_b = User.objects.create_user(username='agencia_alquilo_b', password='password123')

        self.plan = PlanSaaS.objects.create(nombre='Plan Pro Dups', precio_mensual=10.00, limite_propiedades=100, activo=True)
        SuscripcionCliente.objects.create(usuario=self.user_a, plan_saas=self.plan, estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.user_b, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio_a = Portafolio.objects.create(nombre='Inmobiliaria Alfa', propietario=self.user_a)
        self.portafolio_b = Portafolio.objects.create(nombre='Inmobiliaria Beta', propietario=self.user_b)

        self.propiedad_a = Propiedad.objects.create(portafolio=self.portafolio_a, nombre_o_numero='Apto 101-A', estado='ALQUILADA')
        self.propiedad_b = Propiedad.objects.create(portafolio=self.portafolio_b, nombre_o_numero='Apto 202-B', estado='ALQUILADA')

        self.inquilino_a = Inquilino.objects.create(nombre='Inquilino Juan', telefono='809-555-0101', creado_por=self.user_a)
        self.inquilino_b = Inquilino.objects.create(nombre='Inquilino Pedro', telefono='809-555-0202', creado_por=self.user_b)

        self.contrato_a = Contrato.objects.create(
            propiedad=self.propiedad_a,
            inquilino=self.inquilino_a,
            monto_renta=Decimal('10000.00'),
            dia_de_pago=1,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2027, 1, 1),
            activo=True
        )

        self.factura_a = Factura.objects.create(
            contrato=self.contrato_a,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            concepto='Alquiler Noviembre 2026',
            estado='PENDIENTE'
        )

    def test_pago_factura_con_saldo_cero_rechazado(self):
        from .services.pago_service import registrar_pago_factura, ErrorValidacionPago
        # 1. Saldar la factura por completo
        res1 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('10000.00'),
            usuario=self.user_a
        )
        self.assertEqual(res1['factura'].estado, 'PAGADA')
        self.assertEqual(res1['factura'].saldo_pendiente, Decimal('0.00'))

        # 2. Intentar pagar de nuevo sobre la factura cubierta debe lanzar ErrorValidacionPago
        with self.assertRaises(ErrorValidacionPago) as ctx:
            registrar_pago_factura(
                factura_id=self.factura_a.id,
                monto=Decimal('5000.00'),
                usuario=self.user_a
            )
        self.assertEqual(ctx.exception.codigo, 'FACTURA_YA_PAGADA')
        self.assertIn('ya está pagada por completo', ctx.exception.mensaje)

        # 3. Verificar que se auditó el intento rechazado en AuditLog
        log = AuditLog.objects.filter(accion='RECHAZAR', modulo='ReciboPago').first()
        self.assertIsNotNone(log)
        self.assertIn('pagada por completo', log.descripcion)

        # 4. Verificar desde la interfaz web (POST directo)
        self.client.login(username='agencia_alquilo_a', password='password123')
        url = reverse('registrar_pago', args=[self.factura_a.id])
        res_post = self.client.post(url, {'monto': '10000.00', 'metodo_pago': 'TRANSFERENCIA'})
        self.assertEqual(res_post.status_code, 302)
        # Sigue teniendo exactamente 1 recibo
        self.assertEqual(self.factura_a.recibos.count(), 1)

    def test_abono_parcial_seguido_de_otro_que_completa_saldo(self):
        from .services.pago_service import registrar_pago_factura
        # Abono 1: 4,000 de 10,000
        res1 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('4000.00'),
            usuario=self.user_a
        )
        self.assertEqual(res1['recibo'].monto_pagado, Decimal('4000.00'))
        self.assertEqual(res1['factura'].saldo_pendiente, Decimal('6000.00'))
        self.assertEqual(res1['factura'].estado, 'PENDIENTE')

        # Abono 2: 6,000 restantes
        res2 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('6000.00'),
            usuario=self.user_a
        )
        self.assertEqual(res2['recibo'].monto_pagado, Decimal('6000.00'))
        self.assertEqual(res2['factura'].saldo_pendiente, Decimal('0.00'))
        self.assertEqual(res2['factura'].estado, 'PAGADA')
        self.assertEqual(self.factura_a.recibos.count(), 2)

    def test_pago_mayor_al_saldo_rechazado_y_aceptado_con_confirmacion(self):
        from .services.pago_service import registrar_pago_factura, ErrorValidacionPago
        # Intento de pagar 13,000 sobre saldo de 10,000 sin confirmación de saldo a favor
        with self.assertRaises(ErrorValidacionPago) as ctx:
            registrar_pago_factura(
                factura_id=self.factura_a.id,
                monto=Decimal('13000.00'),
                usuario=self.user_a,
                permitir_excedente_a_favor=False
            )
        self.assertEqual(ctx.exception.codigo, 'EXCEDE_SALDO')
        self.assertEqual(ctx.exception.excedente, Decimal('3000.00'))

        # Ahora con confirmación explícita (permitir_excedente_a_favor=True)
        res = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('13000.00'),
            usuario=self.user_a,
            permitir_excedente_a_favor=True
        )
        # Recibo cubre el saldo exacto de 10,000
        self.assertEqual(res['recibo'].monto_pagado, Decimal('10000.00'))
        self.assertEqual(res['factura'].saldo_pendiente, Decimal('0.00'))
        self.assertEqual(res['factura'].estado, 'PAGADA')
        # Excedente de 3,000 queda en saldo a favor del contrato
        self.assertEqual(res['excedente_a_favor'], Decimal('3000.00'))
        self.contrato_a.refresh_from_db()
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('3000.00'))

    def test_mismo_token_idempotencia_enviado_dos_veces(self):
        import uuid
        from .services.pago_service import registrar_pago_factura
        token = uuid.uuid4()

        # Primer envío
        res1 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('5000.00'),
            usuario=self.user_a,
            idempotency_token=token
        )
        self.assertFalse(res1['es_duplicado_idempotente'])
        self.assertEqual(res1['recibo'].idempotency_token, token)
        self.assertEqual(self.factura_a.recibos.count(), 1)

        # Segundo envío idéntico (simulando doble clic o reenvío)
        res2 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('5000.00'),
            usuario=self.user_a,
            idempotency_token=token
        )
        self.assertTrue(res2['es_duplicado_idempotente'])
        self.assertEqual(res2['recibo'].id, res1['recibo'].id)
        # No se creó ningún recibo duplicado
        self.assertEqual(self.factura_a.recibos.count(), 1)
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('5000.00'))

    def test_boton_inteligente_no_puede_pagar_factura_cubierta(self):
        # Saldar la única factura
        from .services.pago_service import registrar_pago_factura
        registrar_pago_factura(self.factura_a.id, Decimal('10000.00'), usuario=self.user_a)

        # El botón inteligente detecta que no hay alquiler pendiente
        self.assertFalse(self.contrato_a.tiene_alquiler_pendiente)
        self.assertIsNone(self.contrato_a.proxima_factura_pendiente)

        # Si el usuario navega directamente por URL GET a la factura cubierta
        self.client.login(username='agencia_alquilo_a', password='password123')
        url = reverse('registrar_pago', args=[self.factura_a.id])
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        content = res.content.decode('utf-8')
        self.assertIn('Esta factura ya está saldada por completo', content)
        self.assertNotIn('name="monto"', content)

    def test_advertencia_posible_duplicado_no_bloquea(self):
        from .services.pago_service import registrar_pago_factura, verificar_posible_duplicado
        # Registrar un primer pago de 3,000 con ref TXN-123
        res1 = registrar_pago_factura(
            factura_id=self.factura_a.id,
            monto=Decimal('3000.00'),
            referencia='TXN-123',
            usuario=self.user_a
        )
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('7000.00'))

        # Detección suave encuentra el pago en la ventana de 48h
        duplicado = verificar_posible_duplicado(self.contrato_a, Decimal('3000.00'), 'TXN-123')
        self.assertIsNotNone(duplicado)
        self.assertEqual(duplicado.id, res1['recibo'].id)

        self.client.login(username='agencia_alquilo_a', password='password123')
        url = reverse('registrar_pago', args=[self.factura_a.id])

        # Enviar sin confirmación de duplicado muestra advertencia sin procesar
        res_advertencia = self.client.post(url, {
            'monto': '3000.00',
            'referencia': 'TXN-123',
            'metodo_pago': 'TRANSFERENCIA'
        })
        self.assertEqual(res_advertencia.status_code, 200)
        self.assertIn('alerta_duplicado', res_advertencia.context)
        self.assertEqual(self.factura_a.recibos.count(), 1)

        # Al confirmar el checkbox confirmar_posible_duplicado=1, procesa el cobro exitosamente
        res_confirmado = self.client.post(url, {
            'monto': '3000.00',
            'referencia': 'TXN-123',
            'metodo_pago': 'TRANSFERENCIA',
            'confirmar_posible_duplicado': '1'
        })
        self.assertEqual(res_confirmado.status_code, 302)
        self.assertEqual(self.factura_a.recibos.count(), 2)
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('4000.00'))

    def test_aislamiento_multitenant_usuario_otra_agencia(self):
        self.client.login(username='agencia_alquilo_b', password='password123')
        url = reverse('registrar_pago', args=[self.factura_a.id])
        res = self.client.get(url)
        self.assertEqual(res.status_code, 404)
        res_post = self.client.post(url, {'monto': '5000.00'})
        self.assertEqual(res_post.status_code, 404)

    def test_comando_deteccion_no_modifica_datos(self):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        recibos_antes = ReciboPago.objects.count()
        facturas_antes = Factura.objects.count()

        call_command('detectar_pagos_duplicados', stdout=out)
        salida = out.getvalue()
        self.assertIn('AUDITORÍA DE PAGOS DUPLICADOS', salida)
        self.assertEqual(ReciboPago.objects.count(), recibos_antes)
        self.assertEqual(Factura.objects.count(), facturas_antes)

    def test_pago_anticipado_guarda_saldo_a_favor_del_contrato(self):
        from .services.pago_service import registrar_anticipo_contrato
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('0.00'))

        res = registrar_anticipo_contrato(
            contrato_id=self.contrato_a.id,
            monto=Decimal('15000.00'),
            referencia='ANTICIPO-2027',
            usuario=self.user_a
        )
        self.assertEqual(res['nuevo_saldo_a_favor'], Decimal('15000.00'))
        self.contrato_a.refresh_from_db()
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('15000.00'))
        self.assertEqual(self.contrato_a.balance_a_favor, Decimal('15000.00'))

    def test_saldo_a_favor_aplica_una_sola_vez_en_robot_diario(self):
        from .services.pago_service import registrar_anticipo_contrato, aplicar_saldo_a_favor_factura
        # 1. Inquilino tiene saldo a favor de 10,000
        registrar_anticipo_contrato(self.contrato_a.id, Decimal('10000.00'), usuario=self.user_a)

        # 2. Se emite la nueva factura mensual de 10,000
        factura_mes = Factura.objects.create(
            contrato=self.contrato_a,
            fecha_emision=date(2026, 12, 1),
            fecha_vencimiento=date(2026, 12, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            concepto='Alquiler Diciembre 2026',
            estado='PENDIENTE'
        )
        # 3. Primera aplicación (robot cron)
        aplicado1 = aplicar_saldo_a_favor_factura(factura_mes)
        self.assertEqual(aplicado1, Decimal('10000.00'))
        factura_mes.refresh_from_db()
        self.contrato_a.refresh_from_db()
        self.assertEqual(factura_mes.saldo_pendiente, Decimal('0.00'))
        self.assertEqual(factura_mes.estado, 'PAGADA')
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('0.00'))

        # 4. Segunda ejecución del robot cron en el mismo día/mes
        aplicado2 = aplicar_saldo_a_favor_factura(factura_mes)
        self.assertEqual(aplicado2, Decimal('0.00'))
        self.assertEqual(factura_mes.recibos.count(), 1)
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('0.00'))

    def test_saldo_a_favor_nunca_queda_negativo_ni_excede_saldo(self):
        from .services.pago_service import registrar_anticipo_contrato, aplicar_saldo_a_favor_factura
        # Caso A: saldo a favor (4,000) menor que factura (10,000)
        registrar_anticipo_contrato(self.contrato_a.id, Decimal('4000.00'), usuario=self.user_a)
        aplicado_a = aplicar_saldo_a_favor_factura(self.factura_a)
        self.assertEqual(aplicado_a, Decimal('4000.00'))
        self.contrato_a.refresh_from_db()
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('0.00'))
        self.factura_a.refresh_from_db()
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('6000.00'))

        # Caso B: saldo a favor (15,000) mayor que saldo pendiente de factura (6,000)
        registrar_anticipo_contrato(self.contrato_a.id, Decimal('15000.00'), usuario=self.user_a)
        aplicado_b = aplicar_saldo_a_favor_factura(self.factura_a)
        self.assertEqual(aplicado_b, Decimal('6000.00'))
        self.contrato_a.refresh_from_db()
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('9000.00'))
        self.factura_a.refresh_from_db()
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('0.00'))
        self.assertEqual(self.factura_a.estado, 'PAGADA')

    def test_anulacion_recibo_recalcula_factura_y_audita(self):
        from .services.pago_service import registrar_pago_factura, anular_pago_recibo
        # Pagar factura
        res = registrar_pago_factura(self.factura_a.id, Decimal('10000.00'), usuario=self.user_a)
        recibo = res['recibo']
        self.factura_a.refresh_from_db()
        self.assertEqual(self.factura_a.estado, 'PAGADA')

        # Anular recibo y pasar el monto a saldo a favor
        res_anulacion = anular_pago_recibo(
            recibo_id=recibo.id,
            usuario=self.user_a,
            motivo='Comprobante bancario rebotado o duplicado',
            destino_excedente='SALDO_A_FAVOR'
        )
        recibo.refresh_from_db()
        self.factura_a.refresh_from_db()
        self.contrato_a.refresh_from_db()

        self.assertEqual(recibo.estado, 'ANULADO')
        self.assertEqual(self.factura_a.saldo_pendiente, Decimal('10000.00'))
        self.assertIn(self.factura_a.estado, ['PENDIENTE', 'ATRASADA'])
        self.assertEqual(self.contrato_a.saldo_a_favor, Decimal('10000.00'))

        # Auditoría registrada
        log_anulado = AuditLog.objects.filter(accion='ANULAR', modulo='ReciboPago').first()
        self.assertIsNotNone(log_anulado)
        self.assertIn('ANULADO', log_anulado.descripcion)


class ConcurrenciaPagosDuplicadosTests(TransactionTestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.user = User.objects.create_user(username='concurrencia_user', password='password123')
        self.plan = PlanSaaS.objects.create(nombre='Plan Concurrencia', precio_mensual=10.00, limite_propiedades=100, activo=True)
        SuscripcionCliente.objects.create(usuario=self.user, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio = Portafolio.objects.create(nombre='Inmobiliaria Concurrente', propietario=self.user)
        self.propiedad = Propiedad.objects.create(portafolio=self.portafolio, nombre_o_numero='Suite 99', estado='ALQUILADA')
        self.inquilino = Inquilino.objects.create(nombre='Inquilino Concurrente', creado_por=self.user)

        self.contrato = Contrato.objects.create(
            propiedad=self.propiedad,
            inquilino=self.inquilino,
            monto_renta=Decimal('10000.00'),
            dia_de_pago=1,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2027, 1, 1),
            activo=True
        )

        self.factura = Factura.objects.create(
            contrato=self.contrato,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            concepto='Alquiler Noviembre 2026 Concurrente',
            estado='PENDIENTE'
        )

    def test_concurrencia_dos_solicitudes_simultaneas_superan_saldo(self):
        """
        Dos solicitudes intentan pagar simultáneamente RD$ 7,000 cada una sobre una factura de RD$ 10,000.
        Gracias a select_for_update() y validación post-bloqueo, solo la primera puede aplicar y la segunda debe ser rechazada.
        """
        import threading
        from .services.pago_service import registrar_pago_factura, ErrorValidacionPago

        resultados = []
        errores = []

        def intentar_pago(num):
            from django.db import connection
            try:
                res = registrar_pago_factura(
                    factura_id=self.factura.id,
                    monto=Decimal('7000.00'),
                    referencia=f'HILO-{num}',
                    usuario=self.user,
                    permitir_excedente_a_favor=False
                )
                resultados.append(res)
            except ErrorValidacionPago as e:
                errores.append(e)
            finally:
                connection.close()

        hilo1 = threading.Thread(target=intentar_pago, args=(1,))
        hilo2 = threading.Thread(target=intentar_pago, args=(2,))

        hilo1.start()
        hilo2.start()

        hilo1.join()
        hilo2.join()

        # Exactamente uno tuvo éxito y el otro fue rechazado
        self.assertEqual(len(resultados), 1)
        self.assertEqual(len(errores), 1)
        self.assertEqual(errores[0].codigo, 'EXCEDE_SALDO')

        self.factura.refresh_from_db()
        self.assertEqual(self.factura.recibos.count(), 1)
        self.assertEqual(self.factura.saldo_pendiente, Decimal('3000.00'))


class PoliticaDestinoMoraTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.plan = PlanSaaS.objects.create(nombre='Plan Mora Test', precio_mensual=10.00, limite_propiedades=100, activo=True)
        self.owner_a = User.objects.create_user(username='dueno_agencia_a', password='password123')
        self.owner_b = User.objects.create_user(username='dueno_agencia_b', password='password123')
        self.asistente_a = User.objects.create_user(username='asistente_agencia_a', password='password123')

        SuscripcionCliente.objects.create(usuario=self.owner_a, plan_saas=self.plan, estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.owner_b, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio_a = Portafolio.objects.create(nombre='Despacho Legal A', propietario=self.owner_a)
        self.portafolio_b = Portafolio.objects.create(nombre='Despacho Legal B', propietario=self.owner_b)

        from .models import AccesoPortafolio
        AccesoPortafolio.objects.create(portafolio=self.portafolio_a, usuario=self.asistente_a, rol='ASISTENTE')

        self.prop_owner_a = PropietarioInmueble.objects.create(
            portafolio=self.portafolio_a,
            nombre='Propietario Alfa',
            tipo_comision='PORCENTAJE',
            porcentaje_comision=Decimal('10.00'),
        )
        self.prop_owner_b = PropietarioInmueble.objects.create(
            portafolio=self.portafolio_b,
            nombre='Propietario Beta',
            tipo_comision='PORCENTAJE',
            porcentaje_comision=Decimal('10.00'),
        )

        self.propiedad_a = Propiedad.objects.create(
            portafolio=self.portafolio_a,
            propietario_inmueble=self.prop_owner_a,
            nombre_o_numero='Apt A-101',
            estado='OCUPADO',
        )
        self.propiedad_b = Propiedad.objects.create(
            portafolio=self.portafolio_b,
            propietario_inmueble=self.prop_owner_b,
            nombre_o_numero='Apt B-202',
            estado='OCUPADO',
        )

        self.inquilino_a = Inquilino.objects.create(nombre='Inquilino Alfa', telefono='809-555-1111', creado_por=self.owner_a)
        self.inquilino_b = Inquilino.objects.create(nombre='Inquilino Beta', telefono='809-555-2222', creado_por=self.owner_b)

        self.contrato_a = Contrato.objects.create(
            propiedad=self.propiedad_a,
            inquilino=self.inquilino_a,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=5,
            porcentaje_mora=Decimal('5.00'),
            activo=True,
        )
        self.contrato_b = Contrato.objects.create(
            propiedad=self.propiedad_b,
            inquilino=self.inquilino_b,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=5,
            porcentaje_mora=Decimal('5.00'),
            activo=True,
        )

    def _crear_factura_con_mora(self, contrato, renta=Decimal('10000.00'), mora=Decimal('500.00'), mes=11, anio=2026):
        factura = Factura.objects.create(
            contrato=contrato,
            fecha_emision=date(anio, mes, 1),
            fecha_vencimiento=date(anio, mes, 5),
            monto_base=renta,
            monto_renta=renta,
            monto_servicios=Decimal('0.00'),
            concepto=f'Renta {mes}/{anio}',
            estado='ATRASADA' if mora > 0 else 'PENDIENTE',
        )
        if mora > 0:
            CargoMora.objects.create(factura=factura, monto=mora, mes_aplicado=mes, anio_aplicado=anio)
        return factura

    def test_politica_propietario_comportamiento_actual(self):
        from .services.pago_service import registrar_pago_factura
        factura = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        res = registrar_pago_factura(factura.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)
        recibo = res['recibo']

        self.assertEqual(recibo.monto_a_mora, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))

        self.client.login(username='dueno_agencia_a', password='password123')
        res_liq = self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 11, 'anio': 2026, 'fecha_pago': '2026-11-15', 'metodo_pago': 'TRANSFERENCIA',
        })
        self.assertEqual(res_liq.status_code, 302)
        liq = LiquidacionPropietario.objects.get(propietario_inmueble=self.prop_owner_a, periodo_mes=11, periodo_anio=2026)
        self.assertEqual(liq.monto_rentas_cobradas, Decimal('10500.00'))
        self.assertEqual(liq.monto_comision, Decimal('1000.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9500.00'))

    def test_politica_agencia_excluye_mora_de_liquidacion_comision_impuestos_y_aparece_en_reportes(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        factura = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        res = registrar_pago_factura(factura.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)
        recibo = res['recibo']

        self.assertEqual(recibo.monto_a_mora, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('500.00'))

        self.client.login(username='dueno_agencia_a', password='password123')
        url_rep = f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=11&anio=2026"
        res_rep = self.client.get(url_rep)
        self.assertEqual(res_rep.status_code, 200)
        self.assertEqual(res_rep.context['total_ingresos'], Decimal('10000.00'))
        self.assertEqual(res_rep.context['total_renta_cobrada'], Decimal('10000.00'))
        self.assertEqual(res_rep.context['monto_comision'], Decimal('1000.00'))
        self.assertEqual(res_rep.context['base_renta_sugerida'], Decimal('1000.00'))
        self.assertEqual(res_rep.context['itbis_18_calculado'], Decimal('180.00'))
        self.assertEqual(res_rep.context['neto_a_liquidar'], Decimal('9000.00'))

        # Opción informativa desactivada: pantalla y PDF no mencionan mora ni 500
        html_rep = res_rep.content.decode('utf-8')
        self.assertNotIn('Mora retenida por administración', html_rep)
        self.assertNotIn('10,500.00', html_rep)

        url_pdf = f"{reverse('imprimir_liquidacion_propietario', args=[self.prop_owner_a.id])}?mes=11&anio=2026"
        res_pdf = self.client.get(url_pdf)
        self.assertEqual(res_pdf.status_code, 200)
        html_pdf = res_pdf.content.decode('utf-8')
        self.assertNotIn('Moras Cobradas', html_pdf)
        self.assertNotIn('Mora retenida', html_pdf)
        self.assertNotIn('10,500.00', html_pdf)
        self.assertIn('$9,000.00', html_pdf)

        # Opción informativa activada: aparece solo como línea informativa y no altera el neto
        self.portafolio_a.mostrar_mora_agencia_en_liquidacion = True
        self.portafolio_a.save()
        res_rep_info = self.client.get(url_rep)
        self.assertIn('Mora retenida por administración (informativo)', res_rep_info.content.decode('utf-8'))
        self.assertEqual(res_rep_info.context['neto_a_liquidar'], Decimal('9000.00'))

        res_pdf_info = self.client.get(url_pdf)
        html_pdf_info = res_pdf_info.content.decode('utf-8')
        self.assertIn('Nota informativa:', html_pdf_info)
        self.assertIn('500.00', html_pdf_info)
        self.assertEqual(res_pdf_info.context['neto_a_pagar'], Decimal('9000.00'))

        # Reporte financiero global incluye cargos por mora como ingreso de agencia
        res_fin = self.client.get(f"{reverse('reporte_financiero')}?mes=11&anio=2026&portafolio_id={self.portafolio_a.id}")
        self.assertEqual(res_fin.status_code, 200)
        self.assertEqual(res_fin.context['total_ingresos_propietario'], Decimal('10000.00'))
        self.assertEqual(res_fin.context['total_mora_agencia'], Decimal('500.00'))
        self.assertEqual(res_fin.context['total_ingresos'], Decimal('10500.00'))

    def test_politica_compartida_redondeo_sin_perder_centavos(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'COMPARTIDA'
        self.portafolio_a.porcentaje_mora_agencia = Decimal('60.00')
        self.portafolio_a.save()

        # 333.33 * 60% = 199.998 -> 200.00 agencia; resto = 133.33 propietario (suma exacta = 333.33)
        # 100.01 * 60% = 60.006 -> 60.01 agencia; resto = 40.00 propietario (suma exacta = 100.01)
        f1 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('333.33'), mes=10, anio=2026)
        r1 = registrar_pago_factura(f1.id, Decimal('10333.33'), fecha_pago=date(2026, 10, 10), usuario=self.owner_a)['recibo']
        self.assertEqual(r1.monto_mora_agencia, Decimal('200.00'))
        self.assertEqual(r1.monto_mora_propietario, Decimal('133.33'))
        self.assertEqual(r1.monto_mora_agencia + r1.monto_mora_propietario, r1.monto_a_mora)

        f2 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('100.01'), mes=11, anio=2026)
        r2 = registrar_pago_factura(f2.id, Decimal('10100.01'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']
        self.assertEqual(r2.monto_mora_agencia, Decimal('60.01'))
        self.assertEqual(r2.monto_mora_propietario, Decimal('40.00'))
        self.assertEqual(r2.monto_mora_agencia + r2.monto_mora_propietario, r2.monto_a_mora)

        self.client.login(username='dueno_agencia_a', password='password123')
        res_rep = self.client.get(f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=11&anio=2026")
        self.assertEqual(res_rep.context['total_mora_cobrada'], Decimal('40.00'))
        self.assertEqual(res_rep.context['total_ingresos'], Decimal('10040.00'))

    def test_excepcion_por_propietario_prevalece_sobre_agencia(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        self.prop_owner_a.politica_mora = 'PROPIETARIO'
        self.prop_owner_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        recibo = registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']
        self.assertEqual(recibo.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))

    def test_cambiar_politica_no_altera_pagos_ni_liquidaciones_anteriores_y_audita(self):
        from .services.pago_service import registrar_pago_factura
        # Pago y liquidación cerrada bajo política PROPIETARIO
        f1 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=10, anio=2026)
        r1 = registrar_pago_factura(f1.id, Decimal('10500.00'), fecha_pago=date(2026, 10, 10), usuario=self.owner_a)['recibo']

        self.client.login(username='dueno_agencia_a', password='password123')
        self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 10, 'anio': 2026, 'fecha_pago': '2026-10-20', 'metodo_pago': 'TRANSFERENCIA',
        })
        liq_oct = LiquidacionPropietario.objects.get(propietario_inmueble=self.prop_owner_a, periodo_mes=10, periodo_anio=2026)

        # Dueño cambia política a AGENCIA desde la vista (AuditLog + vigencia)
        res_edit = self.client.post(reverse('editar_portafolio'), {
            'portafolio_id': self.portafolio_a.id,
            'nombre': self.portafolio_a.nombre,
            'formato_impresion': 'A4',
            'formato_concepto_factura': 'MES_ANIO',
            'config_meses_deposito': 2,
            'config_meses_adelanto': 0,
            'destino_mora': 'AGENCIA',
            'porcentaje_mora_agencia': '0.00',
        })
        self.assertEqual(res_edit.status_code, 302)
        self.portafolio_a.refresh_from_db()
        self.assertEqual(self.portafolio_a.destino_mora, 'AGENCIA')
        self.assertIsNotNone(self.portafolio_a.destino_mora_vigencia_desde)
        self.assertTrue(AuditLog.objects.filter(modulo='PoliticaMora', portafolio=self.portafolio_a).exists())

        # Pago anterior y liquidación cerrada permanecen intactos
        r1.refresh_from_db()
        liq_oct.refresh_from_db()
        self.assertEqual(r1.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(r1.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(liq_oct.monto_rentas_cobradas, Decimal('10500.00'))
        self.assertEqual(liq_oct.monto_neto_pagado, Decimal('9500.00'))

        # Intentar recalcular liquidación cerrada no modifica sus montos
        self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 10, 'anio': 2026, 'fecha_pago': '2026-10-20', 'metodo_pago': 'TRANSFERENCIA',
            'accion_liquidacion': 'recalcular',
        })
        liq_oct.refresh_from_db()
        self.assertEqual(liq_oct.monto_rentas_cobradas, Decimal('10500.00'))

    def test_abono_parcial_solo_mora_se_reparte_y_no_cobra_comision_ni_itbis(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'COMPARTIDA'
        self.portafolio_a.porcentaje_mora_agencia = Decimal('60.00')
        self.portafolio_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('1000.00'))
        # Abono parcial de RD$ 400.00: cubre solo parte de la mora (0 de renta)
        recibo = registrar_pago_factura(f.id, Decimal('400.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']

        self.assertEqual(recibo.monto_a_mora, Decimal('400.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('240.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('160.00'))

        self.client.login(username='dueno_agencia_a', password='password123')
        res_rep = self.client.get(f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=11&anio=2026")
        self.assertEqual(res_rep.context['total_ingresos'], Decimal('160.00'))
        self.assertEqual(res_rep.context['total_renta_cobrada'], Decimal('0.00'))
        self.assertEqual(res_rep.context['monto_comision'], Decimal('0.00'))

    def test_anular_pago_revierte_montos_por_beneficiario(self):
        from .services.pago_service import registrar_pago_factura, anular_pago_recibo
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        recibo = registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']
        self.assertEqual(recibo.monto_mora_agencia, Decimal('500.00'))

        anular_pago_recibo(recibo.id, usuario=self.owner_a, motivo='Error de digitación', destino_excedente='REVERTIR')
        recibo.refresh_from_db()
        self.assertEqual(recibo.estado, 'ANULADO')
        self.assertEqual(recibo.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(recibo.mora_para_agencia, Decimal('0.00'))
        self.assertEqual(recibo.mora_para_propietario, Decimal('0.00'))

        self.client.login(username='dueno_agencia_a', password='password123')
        res_fin = self.client.get(f"{reverse('reporte_financiero')}?mes=11&anio=2026&portafolio_id={self.portafolio_a.id}")
        self.assertEqual(res_fin.context['total_ingresos'], Decimal('0.00'))
        self.assertEqual(res_fin.context['total_mora_agencia'], Decimal('0.00'))

    def test_mora_exonerada_no_genera_ingreso_para_nadie(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        self.client.login(username='dueno_agencia_a', password='password123')
        self.client.post(reverse('quitar_mora_factura', args=[f.id]))
        f.refresh_from_db()
        self.assertTrue(f.mora_exonerada)
        self.assertEqual(f.total_mora, Decimal('0.00'))

        recibo = registrar_pago_factura(f.id, Decimal('10000.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']
        self.assertEqual(recibo.monto_a_mora, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))

    def test_aislamiento_entre_agencias_y_rbac_dueno(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        # Agencia B mantiene PROPIETARIO por defecto
        fb = self._crear_factura_con_mora(self.contrato_b, Decimal('10000.00'), Decimal('500.00'))
        rb = registrar_pago_factura(fb.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_b)['recibo']
        self.assertEqual(rb.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(rb.monto_mora_agencia, Decimal('0.00'))

        # Asistente no puede cambiar la política de la agencia
        self.client.login(username='asistente_agencia_a', password='password123')
        self.client.post(reverse('editar_portafolio'), {
            'portafolio_id': self.portafolio_a.id,
            'nombre': self.portafolio_a.nombre,
            'formato_impresion': 'A4',
            'formato_concepto_factura': 'MES_ANIO',
            'config_meses_deposito': 2,
            'config_meses_adelanto': 0,
            'destino_mora': 'PROPIETARIO',
            'porcentaje_mora_agencia': '0.00',
        })
        self.portafolio_a.refresh_from_db()
        self.assertEqual(self.portafolio_a.destino_mora, 'AGENCIA')

    def test_reportes_excel_y_rentabilidad_cuadran(self):
        import io
        import openpyxl
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'COMPARTIDA'
        self.portafolio_a.porcentaje_mora_agencia = Decimal('60.00')
        self.portafolio_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        # 500 mora -> 300 agencia, 200 propietario
        registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)

        self.client.login(username='dueno_agencia_a', password='password123')
        res_mov = self.client.get(
            f"{reverse('reporte_movimientos_detallados')}?fecha_inicio=2026-11-01&fecha_fin=2026-11-30&portafolio_id={self.portafolio_a.id}"
        )
        self.assertEqual(res_mov.status_code, 200)
        self.assertEqual(res_mov.context['total_ingresos_propietario'], Decimal('10200.00'))
        self.assertEqual(res_mov.context['total_ingresos_mora_agencia'], Decimal('300.00'))
        self.assertEqual(res_mov.context['total_ingresos'], Decimal('10500.00'))
        conceptos = [m['concepto'] for m in res_mov.context['movimientos']]
        self.assertTrue(any('Cargos por mora' in c for c in conceptos))

        res_excel = self.client.get(
            f"{reverse('exportar_movimientos_excel')}?fecha_inicio=2026-11-01&fecha_fin=2026-11-30&portafolio_id={self.portafolio_a.id}"
        )
        self.assertEqual(res_excel.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(res_excel.content))
        ws = wb.active
        valores = [cell.value for row in ws.iter_rows(min_row=7) for cell in row if cell.value is not None]
        self.assertTrue(any('Cargos por mora' in str(v) for v in valores))

        # Rentabilidad excluye mora de la agencia (solo 10,200 del inmueble)
        res_rent = self.client.get(reverse('reporte_rentabilidad'))
        self.assertEqual(res_rent.status_code, 200)
        row_a = next(x for x in res_rent.context['resultado'] if x['propiedad'].id == self.propiedad_a.id)
        self.assertEqual(row_a['ingresos'], 10200.00)

    def test_recibo_inquilino_muestra_mora_igual_en_a4_pos80_pos58(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()
        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        recibo = registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']

        self.client.login(username='dueno_agencia_a', password='password123')
        for fmt in ('A4', 'POS80', 'POS58'):
            self.portafolio_a.formato_impresion = fmt
            self.portafolio_a.save()
            res = self.client.get(reverse('imprimir_recibo', args=[recibo.id]))
            self.assertEqual(res.status_code, 200)
            html = res.content.decode('utf-8')
            self.assertIn('Cargo por Mora:', html)
            self.assertIn('Pago a Mora:', html)
            self.assertIn('500.00', html)
            self.assertIn('10,500.00', html)

    def test_simular_destino_mora_no_modifica_datos(self):
        import io
        from django.core.management import call_command
        from .services.pago_service import registrar_pago_factura

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        recibo = registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)['recibo']
        borrador = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=11,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PENDIENTE',
        )

        out = io.StringIO()
        call_command(
            'simular_destino_mora',
            portafolio_id=self.portafolio_a.id,
            desde='2026-11-01',
            hasta='2026-11-30',
            destino='AGENCIA',
            stdout=out,
        )
        salida = out.getvalue()
        self.assertIn('RD$ 500.00', salida)
        self.assertIn('Liquidaciones abiertas (PENDIENTE) afectadas: 1', salida)

        # No modificó absolutamente nada en BD
        recibo.refresh_from_db()
        borrador.refresh_from_db()
        self.portafolio_a.refresh_from_db()
        self.assertEqual(recibo.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(borrador.monto_neto_pagado, Decimal('9500.00'))
        self.assertEqual(self.portafolio_a.destino_mora, 'PROPIETARIO')

    def test_borrador_liquidacion_avisa_diferencia_antes_de_recalcular(self):
        from .services.pago_service import registrar_pago_factura
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'))
        registrar_pago_factura(f.id, Decimal('10500.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)

        # Borrador previo desactualizado
        borrador = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=11,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PENDIENTE',
        )

        self.client.login(username='dueno_agencia_a', password='password123')
        res_rep = self.client.get(f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=11&anio=2026")
        self.assertIsNotNone(res_rep.context['diferencia_borrador'])
        self.assertIn('El cálculo actual del período difiere del borrador guardado', res_rep.content.decode('utf-8'))

        # Sin confirmación explícita no sobrescribe el borrador
        self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 11, 'anio': 2026, 'fecha_pago': '2026-11-15', 'metodo_pago': 'TRANSFERENCIA',
            'estado_guardar': 'PAGADO',
        })
        borrador.refresh_from_db()
        self.assertEqual(borrador.estado, 'PENDIENTE')
        self.assertEqual(borrador.monto_neto_pagado, Decimal('9500.00'))

        # Con confirmación explícita sí actualiza con los nuevos montos (sin mora de agencia)
        self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 11, 'anio': 2026, 'fecha_pago': '2026-11-15', 'metodo_pago': 'TRANSFERENCIA',
            'estado_guardar': 'PAGADO', 'confirmar_recalculo_borrador': '1',
        })
        borrador.refresh_from_db()
        self.assertEqual(borrador.estado, 'PAGADO')
        self.assertEqual(borrador.monto_rentas_cobradas, Decimal('10000.00'))
        self.assertEqual(borrador.monto_neto_pagado, Decimal('9000.00'))


class SeguridadFase1Test(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.superadmin = User.objects.create_superuser(
            username='superadmin_sec', email='admin@test.com', password='password123'
        )
        self.owner = User.objects.create_user(username='dueno_sec', password='password123')
        self.plan = PlanSaaS.objects.create(
            nombre='Plan Sec', precio_mensual=Decimal('10.00'), limite_propiedades=50, activo=True
        )
        SuscripcionCliente.objects.create(usuario=self.owner, plan_saas=self.plan, estado='ACTIVA')
        self.portafolio = Portafolio.objects.create(nombre='Agencia Sec', propietario=self.owner)
        self.propietario_inm = PropietarioInmueble.objects.create(
            portafolio=self.portafolio, nombre='Propietario Sec'
        )
        self.propiedad = Propiedad.objects.create(
            portafolio=self.portafolio,
            propietario_inmueble=self.propietario_inm,
            nombre_o_numero='Apto Sec 1',
            estado='OCUPADO',
        )
        self.inquilino = Inquilino.objects.create(
            nombre='Inquilino Sec', telefono='8095550101', creado_por=self.owner
        )
        self.contrato = Contrato.objects.create(
            propiedad=self.propiedad,
            inquilino=self.inquilino,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=5,
            porcentaje_mora=Decimal('5.00'),
            activo=True,
        )
        self.factura = Factura.objects.create(
            contrato=self.contrato,
            fecha_emision=date(2026, 11, 1),
            fecha_vencimiento=date(2026, 11, 5),
            monto_base=Decimal('10000.00'),
            monto_renta=Decimal('10000.00'),
            monto_servicios=Decimal('0.00'),
            concepto='Renta 11/2026',
            estado='ATRASADA',
        )
        CargoMora.objects.create(factura=self.factura, monto=Decimal('500.00'), mes_aplicado=11, anio_aplicado=2026)
        self.recibo = ReciboPago.objects.create(
            factura=self.factura,
            monto_pagado=Decimal('1000.00'),
            fecha_pago=date(2026, 11, 6),
            registrado_por=self.owner,
        )

    def test_redireccion_segura_acepta_y_rechaza_urls(self):
        from django.test import RequestFactory
        from .utils import redireccion_segura

        rf = RequestFactory()

        # Ruta relativa interna
        req_rel = rf.post('/accion/', {'next': '/propiedades/?pagina=2'})
        res_rel = redireccion_segura(req_rel, 'dashboard')
        self.assertEqual(res_rel.status_code, 302)
        self.assertEqual(res_rel.url, '/propiedades/?pagina=2')

        # URL absoluta del mismo host (HTTP y HTTPS)
        req_same_http = rf.get('/accion/?next=http://testserver/contratos/')
        res_same_http = redireccion_segura(req_same_http, 'dashboard')
        self.assertEqual(res_same_http.url, 'http://testserver/contratos/')

        req_same_https = rf.get(
            '/accion/',
            {'next': 'https://app.alquilo.test/contratos/'},
            secure=True,
            HTTP_HOST='app.alquilo.test',
        )
        res_same_https = redireccion_segura(req_same_https, 'dashboard')
        self.assertEqual(res_same_https.url, 'https://app.alquilo.test/contratos/')

        # Sin next ni HTTP_REFERER usa fallback
        req_empty = rf.get('/accion/')
        res_empty = redireccion_segura(req_empty, 'lista_contratos')
        self.assertEqual(res_empty.url, reverse('lista_contratos'))

        # URLs maliciosas rechazadas hacia fallback
        urls_peligrosas = [
            'https://otro-sitio.com/phishing',
            'http://otro-sitio.com',
            '//otro-sitio.com/login',
            '///otro-sitio.com',
            'javascript:alert(1)',
            'data:text/html,<script>alert(1)</script>',
            'ftp://testserver/recurso',
            '/\\otro-sitio.com',
        ]
        for mala in urls_peligrosas:
            req_next = rf.get('/accion/', {'next': mala})
            res_next = redireccion_segura(req_next, 'dashboard')
            self.assertEqual(res_next.url, reverse('dashboard'), f"No debió aceptar next={mala!r}")

            req_ref = rf.get('/accion/', HTTP_REFERER=mala)
            res_ref = redireccion_segura(req_ref, 'dashboard')
            self.assertEqual(res_ref.url, reverse('dashboard'), f"No debió aceptar referer={mala!r}")

    def test_vistas_reales_next_y_referer_seguro(self):
        self.client.login(username='dueno_sec', password='password123')

        # 1. gestionar_servicios_contrato: next válido vs externo
        url_serv = reverse('gestionar_servicios_contrato', args=[self.contrato.id])
        res_get_mal = self.client.get(f"{url_serv}?next=https://otro-sitio.com")
        self.assertEqual(res_get_mal.status_code, 200)
        self.assertEqual(res_get_mal.context['next'], '')

        res_ok = self.client.post(f"{url_serv}?next=/contratos/", {'cargo_categoria[]': [], 'cargo_concepto[]': [], 'cargo_monto[]': []})
        self.assertEqual(res_ok.status_code, 302)
        self.assertEqual(res_ok.url, '/contratos/')

        res_bad = self.client.post(url_serv, {
            'next': '//otro-sitio.com/robar',
            'cargo_categoria[]': [],
            'cargo_concepto[]': [],
            'cargo_monto[]': [],
        })
        self.assertEqual(res_bad.status_code, 302)
        self.assertEqual(res_bad.url, reverse('detalle_propiedad', args=[self.propiedad.id]))

        # 2. quitar_mora_factura: next válido vs externo
        url_mora = reverse('quitar_mora_factura', args=[self.factura.id])
        res_mora_ok = self.client.post(url_mora, {'next': '/facturacion/'})
        self.assertEqual(res_mora_ok.status_code, 302)
        self.assertEqual(res_mora_ok.url, '/facturacion/')

        res_mora_bad = self.client.post(url_mora, {'next': 'javascript:alert(1)'}, HTTP_REFERER='https://evil.example/x')
        self.assertEqual(res_mora_bad.status_code, 302)
        self.assertEqual(res_mora_bad.url, reverse('registrar_pago', args=[self.factura.id]))

        # 3. crear_recordatorio_propietario: next externo cae al fallback
        url_rec = reverse('crear_recordatorio_propietario')
        res_rec_bad = self.client.post(url_rec, {
            'propietario': self.propietario_inm.id,
            'titulo': 'Liquidación noviembre',
            'fecha_recordatorio': '2026-12-01',
            'monto_sugerido': '5000.00',
            'prioridad': 'NORMAL',
            'notas': 'Prueba seguridad',
            'next': 'https://otro-sitio.com',
        })
        self.assertEqual(res_rec_bad.status_code, 302)
        self.assertEqual(res_rec_bad.url, reverse('lista_recordatorios_propietarios'))
        self.assertTrue(RecordatorioPagoPropietario.objects.filter(titulo='Liquidación noviembre').exists())

        # 4. enviar_whatsapp_recibo: sin teléfono y con HTTP_REFERER externo -> fallback; con teléfono -> wa.me intacto
        self.inquilino.telefono = ''
        self.inquilino.save()
        url_wa = reverse('enviar_whatsapp_recibo', args=[self.recibo.id])
        res_wa_err = self.client.get(url_wa, HTTP_REFERER='https://otro-sitio.com')
        self.assertEqual(res_wa_err.status_code, 302)
        self.assertEqual(res_wa_err.url, reverse('lista_facturas_global'))

        self.inquilino.telefono = '8095550101'
        self.inquilino.save()
        res_wa_ok = self.client.get(url_wa)
        self.assertEqual(res_wa_ok.status_code, 302)
        self.assertTrue(res_wa_ok['Location'].startswith('https://wa.me/18095550101?text='))

    def test_never_cache_en_recibo_y_solicitud_publicos(self):
        from unittest.mock import patch
        from django.core.signing import SignatureExpired
        from .whatsapp_links import generar_token_recibo

        anon = Client()

        # Recibo público: válido, no-store, manipulado y expirado
        token = generar_token_recibo(self.recibo.id)
        url_recibo = reverse('ver_recibo_publico', kwargs={'token': token})
        res_recibo = anon.get(url_recibo)
        self.assertEqual(res_recibo.status_code, 200)
        self.assertIn('no-store', res_recibo.get('Cache-Control', ''))
        self.assertIn('Inquilino Sec', res_recibo.content.decode('utf-8'))

        res_tampered = anon.get(reverse('ver_recibo_publico', kwargs={'token': token + 'tampered'}))
        self.assertEqual(res_tampered.status_code, 404)

        with patch('django.core.signing.TimestampSigner.unsign', side_effect=SignatureExpired('Expirado')):
            res_expired = anon.get(url_recibo)
            self.assertEqual(res_expired.status_code, 404)

        # Solicitud pública: formulario GET, confirmación POST y estado ya RECIBIDA incluyen no-store
        solicitud = SolicitudAlquiler.objects.create(propiedad=self.propiedad, estado='ENVIADA')
        url_sol = reverse('solicitud_publica', kwargs={'codigo_secreto': solicitud.codigo_secreto})

        res_sol_get = anon.get(url_sol)
        self.assertEqual(res_sol_get.status_code, 200)
        self.assertIn('no-store', res_sol_get.get('Cache-Control', ''))

        res_sol_post = anon.post(url_sol, {
            'nombre_completo': 'Prospecto Prueba',
            'cedula': '001-0000000-1',
            'telefono': '8095559999',
            'cantidad_personas': 2,
            'profesion': 'Abogada',
            'ingresos_mensuales': '50000.00',
        })
        self.assertEqual(res_sol_post.status_code, 200)
        self.assertIn('no-store', res_sol_post.get('Cache-Control', ''))
        self.assertIn('Solicitud enviada', res_sol_post.content.decode('utf-8'))
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, 'RECIBIDA')

        res_sol_done = anon.get(url_sol)
        self.assertEqual(res_sol_done.status_code, 200)
        self.assertIn('no-store', res_sol_done.get('Cache-Control', ''))

    def test_prueba_correo_saas_no_expone_fragmento_clave(self):
        from unittest.mock import patch
        from django.test import override_settings
        from django.contrib.messages import get_messages

        self.client.login(username='superadmin_sec', password='password123')
        clave_ficticia = 'SG.SECRETO1234567890_NO_MOSTRAR'
        with override_settings(EMAIL_HOST_PASSWORD=clave_ficticia):
            with patch('requests.post', side_effect=RuntimeError('Error de red simulado')):
                res = self.client.post(
                    reverse('prueba_correo_saas'),
                    {'correo_prueba': 'destino@ejemplo.com'},
                    follow=True,
                )
        self.assertEqual(res.status_code, 200)
        mensajes = ' '.join(str(m) for m in get_messages(res.wsgi_request))
        self.assertIn('ERROR API', mensajes)
        self.assertNotIn(clave_ficticia[:8], mensajes)
        self.assertNotIn(clave_ficticia, mensajes)

    def test_sin_render_to_pdf_ni_xhtml2pdf_y_arranque_limpio(self):
        from django.conf import settings as dj_settings
        from django.core.management import call_command
        from . import utils as modulo_utils
        from . import views as modulo_views

        self.assertFalse(hasattr(modulo_utils, 'render_to_pdf'))
        self.assertFalse(hasattr(modulo_views, 'render_to_pdf'))

        req_path = os.path.join(dj_settings.BASE_DIR, 'requirements.txt')
        with open(req_path, 'r', encoding='utf-8') as f:
            req_texto = f.read().lower()
        self.assertNotIn('xhtml2pdf', req_texto)

        call_command('check')


class RecalculoLiquidacionesMoraTests(TestCase):
    def setUp(self):
        from .middleware import _thread_local
        _thread_local.usuario = None

        self.plan = PlanSaaS.objects.create(nombre='Plan Recalculo', precio_mensual=10.00, limite_propiedades=100, activo=True)
        self.owner_a = User.objects.create_user(username='dueno_recalc_a', password='password123')
        self.owner_b = User.objects.create_user(username='dueno_recalc_b', password='password123')
        self.asistente_a = User.objects.create_user(username='asistente_recalc_a', password='password123')

        SuscripcionCliente.objects.create(usuario=self.owner_a, plan_saas=self.plan, estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.owner_b, plan_saas=self.plan, estado='ACTIVA')

        self.portafolio_a = Portafolio.objects.create(nombre='Despacho Legal Alfa', propietario=self.owner_a)
        self.portafolio_b = Portafolio.objects.create(nombre='Despacho Legal Beta', propietario=self.owner_b)

        from .models import AccesoPortafolio
        AccesoPortafolio.objects.create(portafolio=self.portafolio_a, usuario=self.asistente_a, rol='ASISTENTE')

        self.prop_owner_a = PropietarioInmueble.objects.create(
            portafolio=self.portafolio_a,
            nombre='Propietario Uno',
            tipo_comision='PORCENTAJE',
            porcentaje_comision=Decimal('10.00'),
        )
        self.prop_owner_b = PropietarioInmueble.objects.create(
            portafolio=self.portafolio_b,
            nombre='Propietario Dos',
            tipo_comision='PORCENTAJE',
            porcentaje_comision=Decimal('10.00'),
        )

        self.propiedad_a = Propiedad.objects.create(
            portafolio=self.portafolio_a,
            propietario_inmueble=self.prop_owner_a,
            nombre_o_numero='Local A-1',
            estado='OCUPADO',
        )
        self.propiedad_b = Propiedad.objects.create(
            portafolio=self.portafolio_b,
            propietario_inmueble=self.prop_owner_b,
            nombre_o_numero='Local B-1',
            estado='OCUPADO',
        )

        self.inquilino_a = Inquilino.objects.create(nombre='Inquilino Uno', telefono='809-555-3100', creado_por=self.owner_a)
        self.inquilino_b = Inquilino.objects.create(nombre='Inquilino Dos', telefono='809-555-3200', creado_por=self.owner_b)

        self.contrato_a = Contrato.objects.create(
            propiedad=self.propiedad_a,
            inquilino=self.inquilino_a,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=5,
            porcentaje_mora=Decimal('5.00'),
            activo=True,
        )
        self.contrato_b = Contrato.objects.create(
            propiedad=self.propiedad_b,
            inquilino=self.inquilino_b,
            fecha_inicio=date(2026, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=5,
            porcentaje_mora=Decimal('5.00'),
            activo=True,
        )

    def _crear_factura_con_mora(self, contrato, renta=Decimal('10000.00'), mora=Decimal('500.00'), mes=9, anio=2026):
        factura = Factura.objects.create(
            contrato=contrato,
            fecha_emision=date(anio, mes, 1),
            fecha_vencimiento=date(anio, mes, 5),
            monto_base=renta,
            monto_renta=renta,
            monto_servicios=Decimal('0.00'),
            concepto=f'Renta {mes:02d}/{anio}',
            estado='ATRASADA' if mora > 0 else 'PENDIENTE',
        )
        if mora > 0:
            CargoMora.objects.create(factura=factura, monto=mora, mes_aplicado=mes, anio_aplicado=anio)
        return factura

    def _crear_recibo_historico_pre_politica(self, factura, monto_pagado, fecha_pago, backfilled=False):
        """Crea un ReciboPago como existía antes de configurar la política de mora."""
        from .services.pago_service import registrar_pago_factura
        recibo = registrar_pago_factura(
            factura.id, monto_pagado, fecha_pago=fecha_pago, usuario=self.owner_a
        )['recibo']
        if backfilled:
            # Simula registro migrado por 0047 donde todo el monto quedó en monto_a_renta
            ReciboPago.objects.filter(pk=recibo.pk).update(
                monto_a_mora=Decimal('0.00'),
                monto_a_servicios=Decimal('0.00'),
                monto_a_renta=monto_pagado,
                monto_mora_propietario=Decimal('0.00'),
                monto_mora_agencia=Decimal('0.00'),
                politica_mora_aplicada='',
                porcentaje_mora_agencia_aplicado=Decimal('0.00'),
            )
            recibo.refresh_from_db()
        return recibo

    def test_simulacion_no_modifica_datos(self):
        import io
        from django.core.management import call_command
        from .models import HistorialLiquidacionPropietario

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=True)
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1050.00'),
            monto_neto_pagado=Decimal('9450.00'),
            estado='PENDIENTE',
        )

        # Cambiar política vigente a AGENCIA
        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        out = io.StringIO()
        call_command(
            'simular_recalculo_liquidaciones',
            portafolio_id=self.portafolio_a.id,
            desde='2026-09',
            hasta='2026-09',
            stdout=out,
        )
        salida = out.getvalue()
        self.assertIn('Liquidaciones elegibles (PENDIENTE): 1', salida)
        self.assertIn('RD$ 500.00', salida)

        self.client.login(username='dueno_recalc_a', password='password123')
        res_web = self.client.get(
            f"{reverse('simular_recalculo_liquidaciones')}?portafolio_id={self.portafolio_a.id}&desde_mes=9&desde_anio=2026&hasta_mes=9&hasta_anio=2026"
        )
        self.assertEqual(res_web.status_code, 200)
        html_web = res_web.content.decode('utf-8')
        self.assertIn('Simulación y Recálculo de Liquidaciones Pendientes', html_web)
        self.assertIn('Resumen por Propietario', html_web)
        self.assertIn('Propietario Uno', html_web)
        res_csv = self.client.get(
            f"{reverse('exportar_simulacion_recalculo')}?portafolio_id={self.portafolio_a.id}&desde_mes=9&desde_anio=2026&hasta_mes=9&hasta_anio=2026&formato=csv"
        )
        self.assertEqual(res_csv.status_code, 200)
        res_xlsx = self.client.get(
            f"{reverse('exportar_simulacion_recalculo')}?portafolio_id={self.portafolio_a.id}&desde_mes=9&desde_anio=2026&hasta_mes=9&hasta_anio=2026&formato=xlsx"
        )
        self.assertEqual(res_xlsx.status_code, 200)

        # Ningún dato fue modificado
        recibo.refresh_from_db()
        liq.refresh_from_db()
        self.assertEqual(recibo.monto_a_mora, Decimal('0.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('10500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9450.00'))
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 0)

    def test_politica_agencia_recalcula_rentas_comision_itbis_neto_y_reportes(self):
        from .models import HistorialLiquidacionPropietario

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        # Caso histórico pre-0046 donde la mora estaba incluida en renta (comisión anterior = 1,050; neto = 9,450)
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=True)
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1050.00'),
            monto_neto_pagado=Decimal('9450.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        self.client.login(username='dueno_recalc_a', password='password123')
        res = self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Aplicar política de mora de la agencia al mes de septiembre',
            },
            follow=True,
        )
        self.assertEqual(res.status_code, 200)

        liq.refresh_from_db()
        recibo.refresh_from_db()
        # Mora sale de rentas cobradas y comisión se recalcula solo sobre alquiler puro (10,000 -> 1,000)
        self.assertEqual(recibo.monto_a_mora, Decimal('500.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('10000.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia + recibo.monto_mora_propietario, recibo.monto_a_mora)

        self.assertEqual(liq.monto_rentas_cobradas, Decimal('10000.00'))
        self.assertEqual(liq.monto_comision, Decimal('1000.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9000.00'))

        # Historial y AuditLog
        hist = HistorialLiquidacionPropietario.objects.get(liquidacion=liq)
        self.assertEqual(hist.monto_neto_pagado_anterior, Decimal('9450.00'))
        self.assertEqual(hist.monto_neto_pagado_nuevo, Decimal('9000.00'))
        self.assertEqual(hist.mora_agencia_nuevo, Decimal('500.00'))
        self.assertTrue(AuditLog.objects.filter(modulo='LiquidacionPropietario', portafolio=self.portafolio_a).exists())

        # ITBIS sugerido 18% en reporte_propietario usa la comisión calculada sin mora de agencia (1,000 -> 180)
        res_rep = self.client.get(f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=9&anio=2026")
        self.assertEqual(res_rep.context['base_renta_sugerida'], Decimal('1000.00'))
        self.assertEqual(res_rep.context['itbis_18_calculado'], Decimal('180.00'))

        # Reportes del mes original (septiembre 2026) muestran Cargos por mora como ingreso de agencia
        res_fin = self.client.get(f"{reverse('reporte_financiero')}?mes=9&anio=2026&portafolio_id={self.portafolio_a.id}")
        self.assertEqual(res_fin.context['total_mora_agencia'], Decimal('500.00'))
        self.assertEqual(res_fin.context['total_ingresos_propietario'], Decimal('10000.00'))

        res_mov = self.client.get(
            f"{reverse('reporte_movimientos_detallados')}?fecha_inicio=2026-09-01&fecha_fin=2026-09-30&portafolio_id={self.portafolio_a.id}"
        )
        self.assertEqual(res_mov.context['total_ingresos_mora_agencia'], Decimal('500.00'))
        self.assertTrue(any('Cargos por mora' in m['concepto'] for m in res_mov.context['movimientos']))

    def test_politica_compartida_60_40_redondeo_y_cuadre(self):
        f1 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('333.33'), mes=8, anio=2026)
        r1 = self._crear_recibo_historico_pre_politica(f1, Decimal('10333.33'), date(2026, 8, 10), backfilled=False)
        liq_aug = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=8,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10333.33'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9333.33'),
            estado='PENDIENTE',
        )

        f2 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('100.01'), mes=9, anio=2026)
        r2 = self._crear_recibo_historico_pre_politica(f2, Decimal('10100.01'), date(2026, 9, 10), backfilled=False)
        liq_sep = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10100.01'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9100.01'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'COMPARTIDA'
        self.portafolio_a.porcentaje_mora_agencia = Decimal('60.00')
        self.portafolio_a.save()

        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 8,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Ajuste política compartida 60/40',
            },
        )

        r1.refresh_from_db()
        r2.refresh_from_db()
        liq_aug.refresh_from_db()
        liq_sep.refresh_from_db()

        # 333.33 * 60% = 200.00 agencia; 133.33 propietario (cuadre exacto = 333.33)
        self.assertEqual(r1.monto_mora_agencia, Decimal('200.00'))
        self.assertEqual(r1.monto_mora_propietario, Decimal('133.33'))
        self.assertEqual(r1.monto_mora_agencia + r1.monto_mora_propietario, r1.monto_a_mora)
        self.assertEqual(liq_aug.monto_neto_pagado, Decimal('9133.33'))

        # 100.01 * 60% = 60.01 agencia; 40.00 propietario (cuadre exacto = 100.01)
        self.assertEqual(r2.monto_mora_agencia, Decimal('60.01'))
        self.assertEqual(r2.monto_mora_propietario, Decimal('40.00'))
        self.assertEqual(r2.monto_mora_agencia + r2.monto_mora_propietario, r2.monto_a_mora)
        self.assertEqual(liq_sep.monto_neto_pagado, Decimal('9040.00'))

    def test_liquidacion_pagada_o_con_transferencia_es_rechazada(self):
        from django.contrib.messages import get_messages
        from .models import HistorialLiquidacionPropietario

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=False)
        liq_pagada = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PAGADO',
            fecha_pago=date(2026, 9, 20),
            referencia_transaccion='TXN-0099',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        self.client.login(username='dueno_recalc_a', password='password123')
        res = self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'liquidacion_ids': [liq_pagada.id],
                'motivo': 'Intento sobre liquidación pagada',
            },
            follow=True,
        )
        mensajes = ' '.join(str(m) for m in get_messages(res.wsgi_request))
        self.assertIn('Esta liquidación ya fue pagada al propietario y no se puede recalcular', mensajes)

        liq_pagada.refresh_from_db()
        recibo.refresh_from_db()
        self.assertEqual(liq_pagada.monto_neto_pagado, Decimal('9500.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 0)

        # También rechazar si tiene estado PENDIENTE pero ya tiene referencia/fecha de transferencia
        liq_pagada.estado = 'PENDIENTE'
        liq_pagada.save(update_fields=['estado'])
        res2 = self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'liquidacion_ids': [liq_pagada.id],
                'motivo': 'Intento sobre liquidación con transferencia',
            },
            follow=True,
        )
        mensajes2 = ' '.join(str(m) for m in get_messages(res2.wsgi_request))
        self.assertIn('Esta liquidación ya fue pagada al propietario y no se puede recalcular', mensajes2)

    def test_mora_exonerada_y_pagos_anulados_no_generan_mora(self):
        from .services.pago_service import registrar_pago_factura, anular_pago_recibo
        from .services.recalculo_liquidacion_service import simular_recalculo_liquidaciones

        # Factura 1: mora exonerada
        f1 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        f1.moras.all().delete()
        f1.mora_exonerada = True
        f1.save()
        r1 = registrar_pago_factura(f1.id, Decimal('10000.00'), fecha_pago=date(2026, 9, 10), usuario=self.owner_a)['recibo']

        # Factura 2: pago con mora anulado
        f2 = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        r2_anulado = registrar_pago_factura(f2.id, Decimal('10500.00'), fecha_pago=date(2026, 9, 11), usuario=self.owner_a)['recibo']
        anular_pago_recibo(r2_anulado.id, usuario=self.owner_a, motivo='Pago duplicado', destino_excedente='REVERTIR')

        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10000.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9000.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        sim = simular_recalculo_liquidaciones(self.portafolio_a, 2026, 9, 2026, 9)
        self.assertEqual(sim['totales']['mora_pasa_a_agencia'], Decimal('0.00'))

        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Verificar exonerada y anulados',
            },
        )
        r1.refresh_from_db()
        r2_anulado.refresh_from_db()
        liq.refresh_from_db()
        self.assertEqual(r1.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(r1.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(r2_anulado.monto_mora_agencia, Decimal('0.00'))
        self.assertEqual(r2_anulado.monto_mora_propietario, Decimal('0.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9000.00'))

    def test_abono_parcial_reclasifica_solo_mora_efectivamente_pagada(self):
        from .services.recalculo_liquidacion_service import simular_recalculo_liquidaciones

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('1000.00'), mes=9, anio=2026)
        # Abono parcial histórico de RD$ 400.00 sobre mora de RD$ 1,000.00
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('400.00'), date(2026, 9, 10), backfilled=True)
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('400.00'),
            monto_comision=Decimal('40.00'),
            monto_neto_pagado=Decimal('360.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'COMPARTIDA'
        self.portafolio_a.porcentaje_mora_agencia = Decimal('60.00')
        self.portafolio_a.save()

        # Simulación marca "revisar manualmente" por reconstrucción parcial histórica
        sim = simular_recalculo_liquidaciones(self.portafolio_a, 2026, 9, 2026, 9)
        fila = sim['filas_elegibles'][0]
        self.assertTrue(fila['requiere_revision_manual'])
        self.assertEqual(fila['mora_pasa_a_agencia'], Decimal('240.00'))

        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Reclasificar abono parcial de mora',
            },
        )
        recibo.refresh_from_db()
        liq.refresh_from_db()
        self.assertEqual(recibo.monto_a_mora, Decimal('400.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('0.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('240.00'))
        self.assertEqual(recibo.monto_mora_propietario, Decimal('160.00'))
        self.assertEqual(recibo.monto_mora_agencia + recibo.monto_mora_propietario, Decimal('400.00'))
        self.assertEqual(liq.monto_rentas_cobradas, Decimal('160.00'))
        self.assertEqual(liq.monto_comision, Decimal('0.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('160.00'))

    def test_idempotencia_y_recibos_inquilino_intactos(self):
        from .models import HistorialLiquidacionPropietario, HistorialMoraReciboPago
        from .whatsapp_links import generar_token_recibo

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=False)
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        self.client.login(username='dueno_recalc_a', password='password123')
        payload = {
            'portafolio_id': self.portafolio_a.id,
            'desde_mes': 9,
            'desde_anio': 2026,
            'hasta_mes': 9,
            'hasta_anio': 2026,
            'motivo': 'Primera corrida de recálculo',
        }
        self.client.post(reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]), payload)
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 1)
        self.assertEqual(HistorialMoraReciboPago.objects.count(), 1)

        # Segunda corrida con la misma política: idempotente, no duplica historial ni cambia montos
        self.client.post(reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]), payload)
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 1)
        self.assertEqual(HistorialMoraReciboPago.objects.count(), 1)

        recibo.refresh_from_db()
        liq.refresh_from_db()
        self.assertEqual(recibo.monto_pagado, Decimal('10500.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9000.00'))

        # Recibo del inquilino (impresión y link público) conserva montos intactos
        res_rec = self.client.get(reverse('imprimir_recibo', args=[recibo.id]))
        self.assertEqual(res_rec.status_code, 200)
        self.assertIn('10,500.00', res_rec.content.decode('utf-8'))
        self.assertIn('500.00', res_rec.content.decode('utf-8'))

        token = generar_token_recibo(recibo.id)
        res_pub = self.client.get(reverse('ver_recibo_publico', args=[token]))
        self.assertEqual(res_pub.status_code, 200)
        self.assertIn('10,500.00', res_pub.content.decode('utf-8'))

    def test_reversion_restaura_version_anterior_exacta_y_bloquea_si_pagada(self):
        from .models import HistorialLiquidacionPropietario

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        recibo = self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=True)
        liq = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1050.00'),
            monto_neto_pagado=Decimal('9450.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Recálculo antes de revertir',
            },
        )
        liq.refresh_from_db()
        recibo.refresh_from_db()
        self.assertEqual(liq.monto_neto_pagado, Decimal('9000.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('500.00'))

        hist = HistorialLiquidacionPropietario.objects.get(liquidacion=liq, tipo_evento='RECALCULO')

        # Revertir mientras sigue sin pagar
        res_rev = self.client.post(
            reverse('revertir_recalculo_liquidacion', args=[hist.id]),
            {'motivo': 'El dueño decidió mantener la versión original'},
            follow=True,
        )
        self.assertEqual(res_rev.status_code, 200)

        liq.refresh_from_db()
        recibo.refresh_from_db()
        hist.refresh_from_db()
        self.assertEqual(liq.monto_rentas_cobradas, Decimal('10500.00'))
        self.assertEqual(liq.monto_comision, Decimal('1050.00'))
        self.assertEqual(liq.monto_neto_pagado, Decimal('9450.00'))
        self.assertEqual(recibo.monto_a_mora, Decimal('0.00'))
        self.assertEqual(recibo.monto_a_renta, Decimal('10500.00'))
        self.assertEqual(recibo.monto_mora_agencia, Decimal('0.00'))
        self.assertTrue(hist.revertida)
        self.assertTrue(
            HistorialLiquidacionPropietario.objects.filter(liquidacion=liq, tipo_evento='REVERSION').exists()
        )

        # Recalcular nuevamente, marcar PAGADO y verificar que la reversión queda bloqueada
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 9,
                'desde_anio': 2026,
                'hasta_mes': 9,
                'hasta_anio': 2026,
                'motivo': 'Segundo recálculo',
            },
        )
        hist2 = HistorialLiquidacionPropietario.objects.filter(liquidacion=liq, tipo_evento='RECALCULO', revertida=False).first()
        liq.refresh_from_db()
        liq.estado = 'PAGADO'
        liq.fecha_pago = date(2026, 9, 25)
        liq.save()

        self.client.post(
            reverse('revertir_recalculo_liquidacion', args=[hist2.id]),
            {'motivo': 'Intento después de pagada'},
        )
        hist2.refresh_from_db()
        liq.refresh_from_db()
        self.assertFalse(hist2.revertida)
        self.assertEqual(liq.monto_neto_pagado, Decimal('9000.00'))

    def test_aislamiento_multitenant_rbac_y_marca_version_recalculada(self):
        from .models import HistorialLiquidacionPropietario

        f = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=9, anio=2026)
        self._crear_recibo_historico_pre_politica(f, Decimal('10500.00'), date(2026, 9, 10), backfilled=False)
        liq_a = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=9,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PENDIENTE',
        )

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        # Dueño de agencia B no puede ver ni afectar liquidaciones de agencia A
        self.client.login(username='dueno_recalc_b', password='password123')
        res_b_sim = self.client.get(f"{reverse('simular_recalculo_liquidaciones')}?portafolio_id={self.portafolio_a.id}")
        self.assertEqual(res_b_sim.status_code, 404)
        res_b_post = self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {'portafolio_id': self.portafolio_a.id, 'desde_mes': 9, 'desde_anio': 2026, 'hasta_mes': 9, 'hasta_anio': 2026, 'motivo': 'Intruso'},
        )
        self.assertEqual(res_b_post.status_code, 404)

        # Asistente de agencia A no puede confirmar recálculo
        self.client.login(username='asistente_recalc_a', password='password123')
        res_asist = self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {'portafolio_id': self.portafolio_a.id, 'desde_mes': 9, 'desde_anio': 2026, 'hasta_mes': 9, 'hasta_anio': 2026, 'motivo': 'Asistente'},
        )
        self.assertEqual(res_asist.status_code, 302)
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 0)

        # Dueño de agencia A genera primero el estado de cuenta antes del recálculo
        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.get(f"{reverse('imprimir_liquidacion_propietario', args=[self.prop_owner_a.id])}?mes=9&anio=2026")

        # Confirmación sin motivo es rechazada
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {'portafolio_id': self.portafolio_a.id, 'desde_mes': 9, 'desde_anio': 2026, 'hasta_mes': 9, 'hasta_anio': 2026, 'motivo': ''},
        )
        self.assertEqual(HistorialLiquidacionPropietario.objects.count(), 0)

        # Confirmación con motivo crea marca 'versión recalculada' oculta por defecto al propietario
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {'portafolio_id': self.portafolio_a.id, 'desde_mes': 9, 'desde_anio': 2026, 'hasta_mes': 9, 'hasta_anio': 2026, 'motivo': 'Corrección aprobada'},
        )
        hist = HistorialLiquidacionPropietario.objects.get(liquidacion=liq_a)
        self.assertTrue(hist.estado_cuenta_previo_emitido)
        self.assertEqual(hist.etiqueta_version, 'versión recalculada')
        self.assertFalse(hist.mostrar_marca_al_propietario)

        # En el PDF al vuelo NO aparece la marca mientras no se active
        res_pdf_oculto = self.client.get(f"{reverse('imprimir_liquidacion_propietario', args=[self.prop_owner_a.id])}?mes=9&anio=2026")
        self.assertNotIn('Versión recalculada', res_pdf_oculto.content.decode('utf-8'))

        # La agencia activa la visibilidad -> ahora sí aparece en el PDF
        self.client.post(reverse('toggle_visibilidad_marca_recalculada', args=[hist.id]))
        res_pdf_visible = self.client.get(f"{reverse('imprimir_liquidacion_propietario', args=[self.prop_owner_a.id])}?mes=9&anio=2026")
        self.assertIn('Versión recalculada', res_pdf_visible.content.decode('utf-8'))

    def test_recalculo_noviembre_sin_borrador_previo_y_con_octubre_pagado(self):
        from .services.recalculo_liquidacion_service import simular_recalculo_liquidaciones

        # Octubre pagado (excluido)
        f_oct = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=10, anio=2026)
        r_oct = self._crear_recibo_historico_pre_politica(f_oct, Decimal('10500.00'), date(2026, 10, 10), backfilled=False)
        liq_oct = LiquidacionPropietario.objects.create(
            propietario_inmueble=self.prop_owner_a,
            periodo_mes=10,
            periodo_anio=2026,
            monto_rentas_cobradas=Decimal('10500.00'),
            monto_comision=Decimal('1000.00'),
            monto_neto_pagado=Decimal('9500.00'),
            estado='PAGADO',
            fecha_pago=date(2026, 10, 20),
        )

        # Noviembre SIN LiquidacionPropietario guardada todavía, pero con cobro de mora
        f_nov = self._crear_factura_con_mora(self.contrato_a, Decimal('10000.00'), Decimal('500.00'), mes=11, anio=2026)
        r_nov = self._crear_recibo_historico_pre_politica(f_nov, Decimal('10500.00'), date(2026, 11, 10), backfilled=True)

        self.portafolio_a.destino_mora = 'AGENCIA'
        self.portafolio_a.save()

        sim = simular_recalculo_liquidaciones(
            self.portafolio_a, 2026, 10, 2026, 11, propietario_id=self.prop_owner_a.id
        )
        self.assertEqual(sim['totales']['elegibles_total'], 1)
        self.assertEqual(sim['totales']['excluidas_pagadas'], 1)
        self.assertEqual(sim['filas_elegibles'][0]['mes'], 11)
        self.assertEqual(sim['filas_elegibles'][0]['mora_pasa_a_agencia'], Decimal('500.00'))

        self.client.login(username='dueno_recalc_a', password='password123')
        self.client.post(
            reverse('aplicar_recalculo_propietario', args=[self.prop_owner_a.id]),
            {
                'portafolio_id': self.portafolio_a.id,
                'desde_mes': 10,
                'desde_anio': 2026,
                'hasta_mes': 11,
                'hasta_anio': 2026,
                'motivo': 'Recalcular noviembre sin afectar octubre pagado',
            },
        )

        # Octubre pagado sigue intacto
        liq_oct.refresh_from_db()
        r_oct.refresh_from_db()
        self.assertEqual(liq_oct.monto_neto_pagado, Decimal('9500.00'))
        self.assertEqual(r_oct.monto_mora_propietario, Decimal('500.00'))
        self.assertEqual(r_oct.monto_mora_agencia, Decimal('0.00'))

        # Noviembre quedó reclasificado y con su borrador PENDIENTE creado + historial
        r_nov.refresh_from_db()
        self.assertEqual(r_nov.monto_mora_agencia, Decimal('500.00'))
        self.assertEqual(r_nov.monto_mora_propietario, Decimal('0.00'))
        liq_nov = LiquidacionPropietario.objects.get(
            propietario_inmueble=self.prop_owner_a, periodo_mes=11, periodo_anio=2026
        )
        self.assertEqual(liq_nov.estado, 'PENDIENTE')
        self.assertEqual(liq_nov.monto_neto_pagado, Decimal('9000.00'))

    def test_itbis_sobre_comision_y_tarjeta_neto_liquidado_pagado(self):
        from .services.pago_service import registrar_pago_factura

        # Caso exacto: renta 32,000, comisión 10% = 3,200 -> ITBIS 18% = 576.00 (no 5,760.00)
        self.contrato_a.monto_renta = Decimal('32000.00')
        self.contrato_a.save()
        f = self._crear_factura_con_mora(self.contrato_a, Decimal('32000.00'), Decimal('0.00'), mes=11, anio=2026)
        registrar_pago_factura(f.id, Decimal('32000.00'), fecha_pago=date(2026, 11, 10), usuario=self.owner_a)

        self.client.login(username='dueno_recalc_a', password='password123')
        url_rep = f"{reverse('reporte_propietario')}?propietario_id={self.prop_owner_a.id}&mes=11&anio=2026"
        res_pend = self.client.get(url_rep)
        self.assertEqual(res_pend.status_code, 200)
        self.assertEqual(res_pend.context['monto_comision'], Decimal('3200.00'))
        self.assertEqual(res_pend.context['base_renta_sugerida'], Decimal('3200.00'))
        self.assertEqual(res_pend.context['itbis_18_calculado'], Decimal('576.00'))
        html_pend = res_pend.content.decode('utf-8')
        self.assertIn('4. Neto a Transferir', html_pend)
        self.assertIn('⏳ PENDIENTE', html_pend)

        # Autocalcular ITBIS desde el backend sin digitar base manual -> debe guardar 576.00
        self.client.post(reverse('registrar_gasto_general'), {
            'next': 'reporte_propietario',
            'propietario_inmueble': self.prop_owner_a.id,
            'categoria': 'ITBIS_18',
            'concepto': '',
            'monto': '',
            'base_imponible_itbis': '',
            'fecha': '2026-11-15',
            'mes': '11',
            'anio': '2026',
        })
        gasto_itbis = GastoGeneralPropietario.objects.filter(
            propietario_inmueble=self.prop_owner_a, categoria='ITBIS_18'
        ).first()
        self.assertIsNotNone(gasto_itbis)
        self.assertEqual(gasto_itbis.monto, Decimal('576.00'))

        # Marcar liquidación como PAGADO -> tarjeta #4 debe cambiar visualmente a Liquidación Pagada
        self.client.post(reverse('procesar_liquidacion_propietario', args=[self.prop_owner_a.id]), {
            'mes': 11,
            'anio': 2026,
            'fecha_pago': '2026-11-20',
            'metodo_pago': 'TRANSFERENCIA',
            'estado_guardar': 'PAGADO',
        })
        res_pag = self.client.get(url_rep)
        html_pag = res_pag.content.decode('utf-8')
        self.assertIn('4. Liquidación Pagada', html_pag)
        self.assertIn('✅ PAGADO', html_pag)
        self.assertIn('20/11/2026', html_pag)
        self.assertNotIn('4. Neto a Transferir', html_pag)



















class PanelPermisosYReglasMoraTests(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_superuser(
            username='superadmin_perm',
            email='super@perm.com',
            password='password123',
        )
        self.dueno_a = User.objects.create_user(
            username='dueno_perm_a',
            email='dueno_a@perm.com',
            password='password123',
        )
        self.asistente_a = User.objects.create_user(
            username='asistente_perm_a',
            email='asistente_a@perm.com',
            password='password123',
        )
        self.dueno_b = User.objects.create_user(
            username='dueno_perm_b',
            email='dueno_b@perm.com',
            password='password123',
        )

        self.portafolio_a = Portafolio.objects.create(nombre='Portafolio Perm A', propietario=self.dueno_a)
        self.portafolio_b = Portafolio.objects.create(nombre='Portafolio Perm B', propietario=self.dueno_b)

        from .models import AccesoPortafolio, SuscripcionCliente
        SuscripcionCliente.objects.create(usuario=self.dueno_a, plan='PRO', estado='ACTIVA')
        SuscripcionCliente.objects.create(usuario=self.dueno_b, plan='PRO', estado='ACTIVA')
        AccesoPortafolio.objects.create(
            portafolio=self.portafolio_a,
            usuario=self.asistente_a,
            rol='ASISTENTE',
        )

        self.prop_a = Propiedad.objects.create(
            portafolio=self.portafolio_a,
            nombre_o_numero='Apt Perm A1',
            precio_alquiler_sugerido=Decimal('10000.00'),
        )
        self.prop_b = Propiedad.objects.create(
            portafolio=self.portafolio_b,
            nombre_o_numero='Apt Perm B1',
            precio_alquiler_sugerido=Decimal('12000.00'),
        )
        self.inq_a = Inquilino.objects.create(
            nombre='Inq Perm A',
            telefono='8095550011',
        )
        self.inq_b = Inquilino.objects.create(
            nombre='Inq Perm B',
            telefono='8095550022',
        )
        self.contrato_a = Contrato.objects.create(
            propiedad=self.prop_a,
            inquilino=self.inq_a,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2027, 1, 1),
            monto_renta=Decimal('10000.00'),
            dia_de_pago=1,
            activo=True,
        )
        self.contrato_b = Contrato.objects.create(
            propiedad=self.prop_b,
            inquilino=self.inq_b,
            fecha_inicio=date(2026, 1, 1),
            fecha_fin=date(2027, 1, 1),
            monto_renta=Decimal('12000.00'),
            dia_de_pago=1,
            activo=True,
        )
        self.factura_a = Factura.objects.create(
            contrato=self.contrato_a,
            concepto='Renta Perm A',
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('10000.00'),
            estado='ATRASADA',
        )
        CargoMora.objects.create(
            factura=self.factura_a,
            mes_aplicado=10,
            anio_aplicado=2026,
            monto=Decimal('500.00'),
        )
        self.factura_b = Factura.objects.create(
            contrato=self.contrato_b,
            concepto='Renta Perm B',
            fecha_emision=date(2026, 10, 1),
            fecha_vencimiento=date(2026, 10, 5),
            monto_base=Decimal('12000.00'),
            estado='ATRASADA',
        )

    def test_asistente_no_ve_ni_puede_quitar_mora_ni_editar_factura_por_defecto(self):
        self.client.login(username='asistente_perm_a', password='password123')

        # No debe ver botón ni modal de quitar mora en las 3 vistas
        for url in [
            reverse('detalle_propiedad', args=[self.prop_a.id]),
            reverse('lista_facturas_global'),
            reverse('registrar_pago', args=[self.factura_a.id]),
        ]:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode('utf-8')
            self.assertNotIn(f'modalQuitarMora{self.factura_a.id}', html)
            self.assertNotIn('editar-superuser', html)

        # POST directo a quitar_mora_factura bloqueado
        self.client.post(reverse('quitar_mora_factura', args=[self.factura_a.id]), {'modo': 'TODO'})
        self.factura_a.refresh_from_db()
        self.assertEqual(self.factura_a.total_mora, Decimal('500.00'))

        # Acceso a editar_factura_superuser y saas_panel_permisos bloqueado
        resp_edit = self.client.get(reverse('editar_factura_superuser', args=[self.factura_a.id]))
        self.assertEqual(resp_edit.status_code, 302)
        resp_panel = self.client.get(reverse('saas_panel_permisos'))
        self.assertEqual(resp_panel.status_code, 302)

    def test_panel_permisos_solo_superuser_y_asignacion_dinamica(self):
        from .models import PermisoUsuarioPortafolio

        # Dueño no puede entrar al panel de permisos
        self.client.login(username='dueno_perm_a', password='password123')
        self.assertEqual(self.client.get(reverse('saas_panel_permisos')).status_code, 302)
        # Dueño no puede editar factura por defecto
        self.assertEqual(
            self.client.get(reverse('editar_factura_superuser', args=[self.factura_a.id])).status_code,
            302,
        )

        # Superusuario entra al panel y habilita editar_factura al dueño A
        self.client.login(username='superadmin_perm', password='password123')
        resp_panel = self.client.get(reverse('saas_panel_permisos'))
        self.assertEqual(resp_panel.status_code, 200)

        self.client.post(reverse('saas_panel_permisos'), {
            'accion': 'guardar',
            'portafolio_id': self.portafolio_a.id,
            'usuario_id': self.dueno_a.id,
            'perm_quitar_mora': 'on',
            'perm_editar_factura': 'on',
            'perm_crear_propiedad': 'on',
            'perm_gestionar_equipo': 'on',
            'perm_recalcular_liquidaciones': 'on',
        })
        self.assertTrue(
            PermisoUsuarioPortafolio.objects.filter(
                portafolio=self.portafolio_a,
                usuario=self.dueno_a,
                puede_editar_factura=True,
            ).exists()
        )

        # Dueño A ahora puede editar su factura en Portafolio A, pero NO la de Portafolio B
        self.client.login(username='dueno_perm_a', password='password123')
        self.assertEqual(
            self.client.get(reverse('editar_factura_superuser', args=[self.factura_a.id])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse('editar_factura_superuser', args=[self.factura_b.id])).status_code,
            302,
        )

        # Superusuario habilita quitar_mora al asistente A y luego restaura defecto
        self.client.login(username='superadmin_perm', password='password123')
        self.client.post(reverse('saas_panel_permisos'), {
            'accion': 'guardar',
            'portafolio_id': self.portafolio_a.id,
            'usuario_id': self.asistente_a.id,
            'perm_quitar_mora': 'on',
        })

        self.client.login(username='asistente_perm_a', password='password123')
        html_det = self.client.get(reverse('detalle_propiedad', args=[self.prop_a.id])).content.decode('utf-8')
        self.assertIn(f'modalQuitarMora{self.factura_a.id}', html_det)

        self.client.post(reverse('quitar_mora_factura', args=[self.factura_a.id]), {'modo': 'TODO'})
        self.factura_a.refresh_from_db()
        self.assertEqual(self.factura_a.total_mora, Decimal('0.00'))

        # Superusuario restaura defecto para asistente A -> vuelve a quedar bloqueado
        self.client.login(username='superadmin_perm', password='password123')
        self.client.post(reverse('saas_panel_permisos'), {
            'accion': 'restaurar',
            'portafolio_id': self.portafolio_a.id,
            'usuario_id': self.asistente_a.id,
        })
        self.assertFalse(
            PermisoUsuarioPortafolio.objects.filter(
                portafolio=self.portafolio_a,
                usuario=self.asistente_a,
            ).exists()
        )
