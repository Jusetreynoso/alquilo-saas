from django.urls import path
from django.contrib.auth import views as auth_views
from . import views
from . import views_portal
from . import views_equipo
from . import views_plantillas

urlpatterns = [
    # Autenticación B2B SaaS
    path('login/', auth_views.LoginView.as_view(template_name='gestion_propiedades/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(next_page='login'), name='logout'),

    # Recuperación de Contraseña
    path('password_reset/', auth_views.PasswordResetView.as_view(template_name='gestion_propiedades/password_reset.html', email_template_name='gestion_propiedades/password_reset_email.html', success_url='/password_reset/done/'), name='password_reset'),
    path('password_reset/done/', auth_views.PasswordResetDoneView.as_view(template_name='gestion_propiedades/password_reset_done.html'), name='password_reset_done'),
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(template_name='gestion_propiedades/password_reset_confirm.html', success_url='/reset/done/'), name='password_reset_confirm'),
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(template_name='gestion_propiedades/password_reset_complete.html'), name='password_reset_complete'),

    # Master Control SaaS
    path('master-control/', views.saas_master_control, name='saas_master_control'),
    path('master-control/cliente/nuevo/', views.crear_cliente_saas, name='crear_cliente_saas'),
    path('master-control/cliente/<int:cliente_id>/editar/', views.editar_suscripcion_saas, name='editar_suscripcion_saas'),
    path('master-control/planes/', views.saas_planes, name='saas_planes'),
    path('master-control/configuracion/', views.editar_configuracion_global, name='editar_configuracion_global'),
    path('master-control/permisos/', views.saas_panel_permisos, name='saas_panel_permisos'),

    # Sitio Comercial Público (Landing Page y Registro)
    path('', views.inicio_comercial, name='inicio_comercial'),
    path('registro/', views.registro_publico, name='registro_publico'),
    
    # Panel Principal Interno
    path('dashboard/', views.dashboard, name='dashboard'),
    
    # Propiedades
    path('propiedades/', views.lista_propiedades, name='lista_propiedades'),
    path('propiedades/crear/', views.crear_propiedad, name='crear_propiedad'),
    path('propiedades/mapa/', views.mapa_propiedades_global, name='mapa_propiedades_global'),
    path('propiedad/<int:propiedad_id>/', views.detalle_propiedad, name='detalle_propiedad'),
    path('propiedad/<int:propiedad_id>/editar/', views.editar_propiedad, name='editar_propiedad'),
    path('propiedad/<int:propiedad_id>/eliminar/', views.eliminar_propiedad, name='eliminar_propiedad'),
    path('propiedad/<int:propiedad_id>/gasto/nuevo/', views.registrar_gasto, name='registrar_gasto'),
    path('propiedad/<int:propiedad_id>/cambio-precio/', views.registrar_cambio_precio_propiedad, name='registrar_cambio_precio_propiedad'),
    
    # Gastos Programados
    path('propiedad/<int:propiedad_id>/gasto-programado/nuevo/', views.crear_gasto_programado, name='crear_gasto_programado'),
    path('gasto-programado/<int:gasto_id>/editar/', views.editar_gasto_programado, name='editar_gasto_programado'),
    path('gasto-programado/<int:gasto_id>/eliminar/', views.eliminar_gasto_programado, name='eliminar_gasto_programado'),
    path('gasto-programado/<int:gasto_id>/pagar/', views.pagar_gasto_programado, name='pagar_gasto_programado'),

    # Contratos
    path('contratos/', views.lista_contratos, name='lista_contratos'),
    path('contratos/crear/', views.crear_contrato, name='crear_contrato'),
    path('contrato/<int:contrato_id>/editar/', views.editar_contrato, name='editar_contrato'), # NUEVA
    path('contrato/<int:contrato_id>/finalizar/', views.finalizar_contrato, name='finalizar_contrato'),
    path('contrato/<int:contrato_id>/imprimir-finiquito/', views.imprimir_liquidacion_deposito, name='imprimir_liquidacion_deposito'),
    path('contrato/<int:contrato_id>/pago-anticipado/', views.registrar_pago_anticipado, name='registrar_pago_anticipado'),
    path('contrato/<int:contrato_id>/imprimir-legal/', views.imprimir_contrato_legal, name='imprimir_contrato_legal'),
    path('contrato/<int:contrato_id>/aumentar-renta/', views.registrar_aumento_renta, name='registrar_aumento_renta'),
    path('contrato/<int:contrato_id>/servicios/', views.gestionar_servicios_contrato, name='gestionar_servicios_contrato'),
    
    # Finanzas y Pagos
    path('facturacion/', views.lista_facturas_global, name='lista_facturas_global'),
    path('facturacion/crear-manual/', views.crear_factura_manual, name='crear_factura_manual'),
    path('facturacion/generar-masivo/', views.generar_facturas_masivas, name='generar_facturas_masivas'),
    path('factura/<int:factura_id>/pagar/', views.registrar_pago, name='registrar_pago'),
    path('factura/<int:factura_id>/prorratear/', views.prorratear_factura_inicial, name='prorratear_factura_inicial'),
    path('factura/<int:factura_id>/quitar-mora/', views.quitar_mora_factura, name='quitar_mora_factura'),
    path('factura/<int:factura_id>/editar-superuser/', views.editar_factura_superuser, name='editar_factura_superuser'),
    path('recibo/<int:recibo_id>/imprimir/', views.imprimir_recibo, name='imprimir_recibo'),
    path('reportes/financiero/', views.reporte_financiero, name='reporte_financiero'),
    path('reportes/movimientos-detallados/', views.reporte_movimientos_detallados, name='reporte_movimientos_detallados'),
    path('reportes/movimientos-detallados/excel/', views.exportar_movimientos_excel, name='exportar_movimientos_excel'),
    path('reportes/movimientos-detallados/enviar-correo/', views.enviar_movimientos_correo, name='enviar_movimientos_correo'),
    path('reportes/rentabilidad/', views.reporte_rentabilidad, name='reporte_rentabilidad'),
    path('reportes/ocupacion/', views.reporte_ocupacion, name='reporte_ocupacion'),
    path('reportes/transparencia/', views.reporte_transparencia, name='reporte_transparencia'),
    path('reportes/morosidad/', views.reporte_morosos, name='reporte_morosos'),
    path('reportes/estado-propiedades/', views.reporte_estado_propiedades_propietario, name='reporte_estado_propiedades_propietario'),
    path('reportes/estado-propiedades/excel/', views.exportar_estado_propiedades_excel, name='exportar_estado_propiedades_excel'),
    path('reportes/estado-propiedades/imprimir/', views.imprimir_estado_propiedades_propietario, name='imprimir_estado_propiedades_propietario'),
    path('reportes/propietario/', views.reporte_propietario, name='reporte_propietario'),
    path('reportes/propietario/liquidar/<int:propietario_id>/', views.procesar_liquidacion_propietario, name='procesar_liquidacion_propietario'),
    path('reportes/propietario/imprimir-liquidacion/<int:propietario_id>/', views.imprimir_liquidacion_propietario, name='imprimir_liquidacion_propietario'),
    path('reportes/propietario/ver-comprobante/<int:liquidacion_id>/', views.ver_comprobante_liquidacion, name='ver_comprobante_liquidacion'),
    path('reportes/propietario/recalculo-mora/', views.simular_recalculo_liquidaciones_view, name='simular_recalculo_liquidaciones'),
    path('reportes/propietario/recalculo-mora/exportar/', views.exportar_simulacion_recalculo, name='exportar_simulacion_recalculo'),
    path('reportes/propietario/recalculo-mora/aplicar/<int:propietario_id>/', views.aplicar_recalculo_propietario_view, name='aplicar_recalculo_propietario'),
    path('reportes/propietario/recalculo-mora/visibilidad/<int:historial_id>/', views.toggle_visibilidad_marca_recalculada_view, name='toggle_visibilidad_marca_recalculada'),
    path('reportes/propietario/recalculo-mora/revertir/<int:historial_id>/', views.revertir_recalculo_liquidacion_view, name='revertir_recalculo_liquidacion'),
    path('reportes/propietario/marcar-enviado/<int:propietario_id>/', views.marcar_estado_cuenta_enviado_view, name='marcar_estado_cuenta_enviado'),

    # Propietarios de Inmuebles
    path('propietarios/', views.lista_propietarios, name='lista_propietarios'),
    path('propietario/crear/', views.crear_propietario, name='crear_propietario'),
    path('propietario/<int:propietario_id>/', views.detalle_propietario, name='detalle_propietario'),
    path('propietario/<int:propietario_id>/editar/', views.editar_propietario, name='editar_propietario'),
    path('recordatorios-propietarios/', views.lista_recordatorios_propietarios, name='lista_recordatorios_propietarios'),
    path('recordatorios-propietarios/crear/', views.crear_recordatorio_propietario, name='crear_recordatorio_propietario'),
    path('recordatorios-propietarios/<int:recordatorio_id>/cambiar-estado/<str:nuevo_estado>/', views.cambiar_estado_recordatorio_propietario, name='cambiar_estado_recordatorio_propietario'),
    path('recordatorios-propietarios/<int:recordatorio_id>/eliminar/', views.eliminar_recordatorio_propietario, name='eliminar_recordatorio_propietario'),

    # Gastos Generales y Deducciones
    path('gastos-generales/', views.lista_gastos_generales, name='lista_gastos_generales'),
    path('gastos-generales/crear/', views.registrar_gasto_general, name='registrar_gasto_general'),
    path('gasto-general/<int:gasto_id>/eliminar/', views.eliminar_gasto_general, name='eliminar_gasto_general'),

    path('auditoria/', views.vista_auditoria, name='auditoria'),

    # Rutas limpias
    path('propiedad/<int:propiedad_id>/solicitud/nueva/', views.generar_solicitud, name='generar_solicitud'),

    path('solicitud/<int:solicitud_id>/ver/', views.ver_solicitud, name='ver_solicitud'),

    path('solicitud/<uuid:codigo_secreto>/', views.solicitud_publica, name='solicitud_publica'),

    # Mantenimientos (Helpdesk)
    path('mantenimientos/', views.lista_mantenimientos_global, name='lista_mantenimientos_global'),
    path('mantenimientos/<int:mantenimiento_id>/cambiar-estado/', views.cambiar_estado_mantenimiento, name='cambiar_estado_mantenimiento'),
    path('mantenimientos/crear/', views.crear_mantenimiento_global, name='crear_mantenimiento_global'),

    # Inquilinos
    path('inquilinos/', views.lista_inquilinos, name='lista_inquilinos'),
    path('inquilinos/crear/', views.crear_inquilino, name='crear_inquilino'),
    path('inquilino/<int:inquilino_id>/', views.detalle_inquilino, name='detalle_inquilino'),
    path('inquilino/<int:inquilino_id>/editar/', views.editar_inquilino, name='editar_inquilino'),
    
    # SaaS Core
    path('aviso-pago/', views.aviso_pago, name='aviso_pago'),
    path('master-control/', views.saas_master_control, name='saas_master_control'),
    path('master-control/cliente/nuevo/', views.crear_cliente_saas, name='crear_cliente_saas'),
    path('master-control/cliente/<int:cliente_id>/editar/', views.editar_suscripcion_saas, name='editar_suscripcion_saas'),
    path('master-control/cliente/<int:cliente_id>/emitir-factura/', views.emitir_factura_saas_cliente, name='emitir_factura_saas_cliente'),
    path('master-control/generar-corte/', views.generar_corte_saas, name='generar_corte_saas'),
    path('master-control/recaudacion/', views.saas_facturacion, name='saas_facturacion'),
    path('master-control/detector-fugas/', views.saas_detector_fugas, name='saas_detector_fugas'),
    path('master-control/test-email/', views.prueba_correo_saas, name='prueba_correo_saas'),
    path('master-control/diagnostico-cloudinary/', views.saas_diagnostico_cloudinary, name='saas_diagnostico_cloudinary'),
    path('master-control/factura/<int:factura_id>/pagar/', views.marcar_factura_saas_pagada, name='marcar_factura_saas_pagada'),
    path('mi-suscripcion/', views.mi_suscripcion, name='mi_suscripcion'),
    path('mi-suscripcion/comprobante/<int:factura_id>/', views.subir_comprobante_saas, name='subir_comprobante_saas'),
    
    # --- PORTAL DEL INQUILINO (B2C) ---
    path('portal/login/', views_portal.portal_login, name='portal_login'),
    path('portal/dashboard/', views_portal.portal_dashboard, name='portal_dashboard'),
    path('portal/mantenimiento/', views_portal.portal_mantenimiento, name='portal_mantenimiento'),
    path('portal/logout/', views_portal.portal_logout, name='portal_logout'),

    # --- EQUIPO OPERATIVO Y CONFIG B2B ---
    path('portafolio/ajustes/', views.editar_portafolio, name='editar_portafolio'),
    path('mi-equipo/', views_equipo.mi_equipo, name='mi_equipo'),
    path('mi-equipo/invitar/', views_equipo.crear_asistente, name='crear_asistente'),
    path('mi-equipo/password/<int:usuario_id>/', views_equipo.cambiar_password, name='cambiar_password'),
    path('mi-equipo/revocar/<int:acceso_id>/', views_equipo.eliminar_asistente, name='eliminar_asistente'),
    
    # --- PLANTILLAS DE CONTRATO ---
    path('plantillas/', views_plantillas.lista_plantillas, name='lista_plantillas'),
    path('plantillas/crear/', views_plantillas.editar_plantilla, name='crear_plantilla'),
    path('plantillas/editar/<int:plantilla_id>/', views_plantillas.editar_plantilla, name='editar_plantilla'),
    path('plantillas/eliminar/<int:plantilla_id>/', views_plantillas.eliminar_plantilla, name='eliminar_plantilla'),

    # --- MARKETPLACE PÚBLICO ---
    path('marketplace/', views.marketplace_catalogo, name='marketplace_catalogo'),
    path('marketplace/publicacion/<int:pk>/', views.marketplace_detalle, name='marketplace_detalle'),
    path('propiedad/<int:propiedad_id>/marketplace/crear/', views.crear_publicacion_marketplace, name='crear_publicacion_marketplace'),
    path('propiedad/<int:propiedad_id>/marketplace/editar/', views.editar_publicacion_marketplace, name='editar_publicacion_marketplace'),
    path('propiedad/<int:propiedad_id>/marketplace/republicar/', views.republicar_publicacion_marketplace, name='republicar_publicacion_marketplace'),
    path('propiedad/<int:propiedad_id>/marketplace/borrar/', views.borrar_publicacion_marketplace, name='borrar_publicacion_marketplace'),
    path('marketplace/imagen/<int:imagen_id>/eliminar/', views.eliminar_imagen_publicacion, name='eliminar_imagen_publicacion'),

    # --- RESPALDOS, EXPORTACIÓN Y PAPELERA DE RECICLAJE ---
    path('respaldos/', views.respaldos_exportacion, name='respaldos_exportacion'),
    path('respaldos/exportar-datos/', views.exportar_datos_csv_zip, name='exportar_datos_csv_zip'),
    path('respaldos/exportar-archivos/', views.exportar_archivos_adjuntos_zip, name='exportar_archivos_adjuntos_zip'),
    path('respaldos/backup-db/', views.descargar_backup_db, name='descargar_backup_db'),
    path('papelera/', views.papelera_reciclaje, name='papelera_reciclaje'),
    path('papelera/restaurar-propiedad/<int:propiedad_id>/', views.restaurar_propiedad, name='restaurar_propiedad'),

    # --- NUEVAS FUNCIONALIDADES OPERATIVAS ---
    path('propiedad/<int:propiedad_id>/galeria/subir/', views.subir_imagen_galeria, name='subir_imagen_galeria'),
    path('galeria/imagen/<int:imagen_id>/eliminar/', views.eliminar_imagen_galeria, name='eliminar_imagen_galeria'),
    path('solicitud/<int:solicitud_id>/devolver/', views.devolver_solicitud_alquiler, name='devolver_solicitud_alquiler'),
    path('master-control/importar-cartera-basora/', views.importar_cartera_basora_web, name='importar_cartera_basora_web'),
    path('propietario/<int:propietario_id>/imprimir-situacion/', views.imprimir_estado_situacion_propietario, name='imprimir_estado_situacion_propietario'),

    # --- WHATSAPP COBRANZAS Y RECIBOS PÚBLICOS ---
    path('recibo/publico/<str:token>/', views.ver_recibo_publico, name='ver_recibo_publico'),
    path('factura/<int:factura_id>/whatsapp/<str:tipo>/', views.enviar_whatsapp_factura, name='enviar_whatsapp_factura'),
    path('recibo/<int:recibo_id>/whatsapp/', views.enviar_whatsapp_recibo, name='enviar_whatsapp_recibo'),
    path('recibo/<int:recibo_id>/confirmacion/', views.confirmacion_pago_recibo, name='confirmacion_pago_recibo'),
]