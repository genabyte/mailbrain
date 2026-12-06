"""Correos y análisis ficticios de la Fase 1.

Todo el contenido es inventado. No se conecta a ningún buzón ni proveedor.
"""

from __future__ import annotations

from datetime import datetime

from app.domain.enums import AIProviderKind, AnalysisStatus, Category, Priority
from app.schemas.ai import AnalysisResult, DetectedAction, EmailAnalysis, ExtractedData
from app.schemas.messages import ActivityEvent, MessageDetail


def _analysis(
    *,
    summary: str,
    category: Category,
    priority: Priority,
    extracted: ExtractedData,
    actions: list[DetectedAction] | None = None,
    model: str = "qwen2.5:7b-instruct",
) -> AnalysisResult:
    return AnalysisResult(
        analysis=EmailAnalysis(
            summary=summary,
            category=category,
            category_raw=category.value,
            priority=priority,
            extracted=extracted,
            actions=actions or [],
        ),
        provider=AIProviderKind.MOCK,
        model=model,
        prompt_version="phase1-mock-v1",
        is_cloud=False,
        duration_ms=420,
        input_tokens=812,
        output_tokens=196,
    )


ANALYSIS_FIXTURES: dict[str, AnalysisResult] = {
    "MSG-1042": _analysis(
        summary="La proveedora Envíos Norte remite la factura FN-2026-0881 por 1.248,50 € correspondiente al servicio de septiembre. Solicitan confirmación de recepción.",
        category=Category.FACTURA,
        priority=Priority.ALTA,
        extracted=ExtractedData(
            company="Envíos Norte S.L.",
            email="facturacion@enviosnorte.es",
            invoice_number="FN-2026-0881",
            date="2026-11-18",
            amount="1.248,50 €",
            references=["Servicio septiembre"],
            deadlines=["2026-11-30"],
            requested_actions=["Confirmar recepción de la factura"],
        ),
        actions=[DetectedAction(kind="confirmar_pedido", label="Confirmar recepción", detail="FN-2026-0881")],
    ),
    "MSG-1041": _analysis(
        summary="Cliente reporta que el módulo de exportación devuelve un error 500 al generar informes PDF. Aporta capturas y solicita una revisión durante el día de hoy.",
        category=Category.INCIDENCIA,
        priority=Priority.ALTA,
        extracted=ExtractedData(
            name="Laura Martín",
            company="Grupo Aranda",
            email="l.martin@grupoaranda.es",
            references=["Error 500", "Exportación PDF"],
            deadlines=["2026-11-21"],
        ),
        actions=[DetectedAction(kind="revisar_incidencia", label="Revisar incidencia", detail="Error 500 en exportación PDF")],
    ),
    "MSG-1040": _analysis(
        summary="Confirmación de pedido 2026-4417 por 24 unidades. El cliente pregunta si es posible adelantar la entrega al jueves.",
        category=Category.PEDIDO,
        priority=Priority.MEDIA,
        extracted=ExtractedData(
            name="Carlos Ruiz",
            company="Distribuciones Ruiz",
            order_number="2026-4417",
            amount="3.600,00 €",
            date="2026-11-20",
            requested_actions=["Confirmar nueva fecha de entrega"],
        ),
        actions=[DetectedAction(kind="confirmar_pedido", label="Confirmar pedido", detail="2026-4417")],
    ),
    "MSG-1037": _analysis(
        summary="Proveedor informa de un cambio de horario de entrega a partir de diciembre. No requiere respuesta.",
        category=Category.PROVEEDOR,
        priority=Priority.BAJA,
        extracted=ExtractedData(company="Transportes Lira", date="2026-11-19"),
    ),
    "MSG-1036": _analysis(
        summary="Oferta comercial para renovar la licencia anual con un descuento del 12 % si se firma antes de fin de mes.",
        category=Category.VENTAS,
        priority=Priority.MEDIA,
        extracted=ExtractedData(
            company="Nube Semántica",
            email="ofertas@nubesemantica.com",
            amount="4.400,00 €",
            deadlines=["2026-11-30"],
        ),
        actions=[DetectedAction(kind="solicitar_informacion", label="Solicitar información", detail="Condiciones de renovación")],
    ),
    "MSG-1034": _analysis(
        summary="Recursos humanos comparte el calendario de evaluaciones del cuarto trimestre y recuerda la fecha límite para autoevaluaciones.",
        category=Category.RRHH,
        priority=Priority.MEDIA,
        extracted=ExtractedData(
            company="Genabyte",
            deadlines=["2026-11-25"],
            references=["Evaluaciones Q4"],
        ),
        actions=[DetectedAction(kind="responder", label="Responder", detail="Confirmar autoevaluación")],
    ),
    "MSG-1033": _analysis(
        summary="Mensaje publicitario no solicitado con enlaces de promoción. No parece relevante para la bandeja de entrada.",
        category=Category.SPAM,
        priority=Priority.BAJA,
        extracted=ExtractedData(company="Ofertas Diarias"),
    ),
    "MSG-1031": _analysis(
        summary="Factura rectificativa FR-2026-0142 que sustituye a la emitida por error el pasado 10 de noviembre.",
        category=Category.FACTURA,
        priority=Priority.MEDIA,
        extracted=ExtractedData(
            company="Consultoría Bermejo",
            invoice_number="FR-2026-0142",
            date="2026-11-17",
            amount="820,00 €",
            references=["Sustituye a FACT-2026-330"],
        ),
    ),
    "MSG-1030": _analysis(
        summary="Pedido urgente 2026-4429 de 6 equipos. Solicitan confirmación de stock antes de las 16:00.",
        category=Category.PEDIDO,
        priority=Priority.ALTA,
        extracted=ExtractedData(
            name="Marta Solís",
            company="Clínica Vega",
            order_number="2026-4429",
            deadlines=["2026-11-21 16:00"],
        ),
        actions=[DetectedAction(kind="confirmar_pedido", label="Confirmar stock", detail="2026-4429")],
    ),
    "MSG-1028": _analysis(
        summary="Incidencia leve en el formulario de contacto: el campo teléfono no valida formatos internacionales.",
        category=Category.INCIDENCIA,
        priority=Priority.MEDIA,
        extracted=ExtractedData(name="Sergio Peña", references=["Formulario de contacto"]),
        actions=[DetectedAction(kind="revisar_incidencia", label="Revisar incidencia", detail="Validación de teléfono")],
    ),
    "MSG-1026": _analysis(
        summary="Propuesta para ampliar el equipo de soporte con dos perfiles senior. Solicitan validación presupuestaria.",
        category=Category.VENTAS,
        priority=Priority.ALTA,
        extracted=ExtractedData(
            company="Talent Bridge",
            amount="7.900,00 €/mes",
            deadlines=["2026-11-24"],
        ),
        actions=[DetectedAction(kind="responder", label="Responder", detail="Validación presupuestaria")],
    ),
    "MSG-1025": _analysis(
        summary="Boletín mensual con novedades del sector y próximos eventos. No requiere acción.",
        category=Category.INFORMATIVO,
        priority=Priority.BAJA,
        extracted=ExtractedData(company="Observatorio Digital", date="2026-11-15"),
    ),
}


def _message(
    message_id: str,
    sender_name: str,
    sender_email: str,
    subject: str,
    body_text: str,
    sent_at: datetime,
    category: Category,
    priority: Priority,
) -> MessageDetail:
    fixture = ANALYSIS_FIXTURES.get(message_id)
    status = AnalysisStatus.ANALYZED if fixture else AnalysisStatus.PENDING
    if message_id == "MSG-1038":
        status = AnalysisStatus.ERROR

    return MessageDetail(
        id=message_id,
        sender_name=sender_name,
        sender_email=sender_email,
        subject=subject,
        snippet=body_text.replace("\n", " ")[:128],
        sent_at=sent_at,
        category=category,
        priority=priority,
        status=status,
        is_cloud=False,
        recipients=["equipo@genabyte.com", "admin@genabyte.com"],
        body_text=body_text,
        analysis=fixture.analysis if fixture else None,
        provider=fixture.provider if fixture else None,
        model=fixture.model if fixture else None,
        prompt_version=fixture.prompt_version if fixture else None,
        input_tokens=fixture.input_tokens if fixture else None,
        output_tokens=fixture.output_tokens if fixture else None,
    )


MOCK_MESSAGES: list[MessageDetail] = [
    _message(
        "MSG-1042", "Envíos Norte", "facturacion@enviosnorte.es",
        "Factura FN-2026-0881 — servicio de septiembre",
        "Estimados señores:\n\nAdjuntamos la factura FN-2026-0881 por importe de 1.248,50 € correspondiente al servicio de mensajería de septiembre.\n\nAgradeceremos confirmar su recepción antes del 30 de noviembre.\n\nSaludos,\nDepartamento de facturación",
        datetime(2026, 11, 21, 10, 42), Category.FACTURA, Priority.ALTA,
    ),
    _message(
        "MSG-1041", "Laura Martín", "l.martin@grupoaranda.es",
        "Error 500 al exportar informes PDF",
        "Hola equipo:\n\nDesde esta mañana, el módulo de exportación devuelve error 500 al generar informes en PDF. Adjunto capturas del navegador.\n\n¿Podríais revisarlo hoy mismo? Nos está bloqueando el cierre mensual.\n\nGracias,\nLaura",
        datetime(2026, 11, 21, 9, 18), Category.INCIDENCIA, Priority.ALTA,
    ),
    _message(
        "MSG-1040", "Carlos Ruiz", "carlos@distribucionesruiz.es",
        "Pedido 2026-4417 — confirmación y posible adelanto <script>alert('x')</script>",
        "Buenos días:\n\nConfirmamos el pedido 2026-4417 por 24 unidades. Quisiéramos saber si es posible adelantar la entrega al jueves.\n\nTambién revisamos que el texto <b>no se ejecute</b> en la interfaz.\n\nUn saludo,\nCarlos",
        datetime(2026, 11, 20, 18, 5), Category.PEDIDO, Priority.MEDIA,
    ),
    _message(
        "MSG-1039", "Ana Serrano", "ana@campañaSur.es",
        "Propuesta de campaña de otoño",
        "Hola:\n\nNos gustaría presentaros una propuesta de campaña para el próximo trimestre. ¿Tenéis disponibilidad para una reunión esta semana?\n\nSaludos,\nAna",
        datetime(2026, 11, 20, 15, 30), Category.COMERCIAL, Priority.MEDIA,
    ),
    _message(
        "MSG-1038", "Diego Ferrer", "diego@nova-sistemas.es",
        "No puedo acceder al panel de clientes",
        "Hola:\n\nEl inicio de sesión del panel de clientes me devuelve un error de autenticación. He probado a restablecer la contraseña sin éxito.\n\nGracias,\nDiego",
        datetime(2026, 11, 20, 12, 12), Category.SOPORTE, Priority.ALTA,
    ),
    _message(
        "MSG-1037", "Transportes Lira", "operaciones@lira-trans.es",
        "Cambio de horario de entregas a partir de diciembre",
        "Estimados clientes:\n\nA partir del 1 de diciembre ampliaremos el horario de entregas hasta las 19:00. No es necesario realizar ninguna acción.\n\nAtentamente,\nTransportes Lira",
        datetime(2026, 11, 19, 17, 45), Category.PROVEEDOR, Priority.BAJA,
    ),
    _message(
        "MSG-1036", "Nube Semántica", "ofertas@nubesemantica.com",
        "Renovación anual con descuento del 12 %",
        "Hola:\n\nPodemos aplicar un 12 % de descuento en la renovación anual si confirmamos el acuerdo antes del 30 de noviembre.\n\n¿Queréis que os enviemos las condiciones?\n\nSaludos,\nEquipo comercial",
        datetime(2026, 11, 19, 11, 20), Category.VENTAS, Priority.MEDIA,
    ),
    _message(
        "MSG-1035", "Observatorio Digital", "news@observatoriodigital.es",
        "Boletín de novedades del sector",
        "Este mes repasamos las principales tendencias en automatización y las fechas de los próximos eventos del sector.\n\nSuscripción gestionada desde el portal web.",
        datetime(2026, 11, 18, 16, 0), Category.INFORMATIVO, Priority.BAJA,
    ),
    _message(
        "MSG-1034", "Recursos Humanos", "rrhh@genabyte.com",
        "Calendario de evaluaciones Q4",
        "Equipo:\n\nRecordamos que las autoevaluaciones del cuarto trimestre deben completarse antes del 25 de noviembre. El calendario de entrevistas está disponible en el portal interno.\n\nSaludos,\nRR. HH.",
        datetime(2026, 11, 18, 10, 15), Category.RRHH, Priority.MEDIA,
    ),
    _message(
        "MSG-1033", "Ofertas Diarias", "promo@ofertasdiarias.example",
        "Últimas ofertas solo para ti",
        "Descuentos increíbles en productos seleccionados. Haz clic aquí para ver más. Si no deseas recibir estos mensajes, ignora este correo.",
        datetime(2026, 11, 17, 20, 5), Category.SPAM, Priority.BAJA,
    ),
    _message(
        "MSG-1032", "Iván Costa", "ivan.costa@estudio-costa.es",
        "Consulta sobre disponibilidad",
        "Hola:\n\nQuisiera saber si tenéis disponibilidad para revisar un pequeño proyecto de automatización documental.\n\nGracias de antemano,\nIván",
        datetime(2026, 11, 17, 13, 48), Category.OTROS, Priority.BAJA,
    ),
    _message(
        "MSG-1031", "Consultoría Bermejo", "facturas@bermejo-consulting.es",
        "Factura rectificativa FR-2026-0142",
        "Estimados señores:\n\nAdjuntamos la factura rectificativa FR-2026-0142, que sustituye a la FACT-2026-330 emitida por error el 10 de noviembre.\n\nEl importe rectificado es de 820,00 €.",
        datetime(2026, 11, 17, 9, 32), Category.FACTURA, Priority.MEDIA,
    ),
    _message(
        "MSG-1030", "Marta Solís", "marta@clinicavega.es",
        "Urgente: pedido 2026-4429",
        "Buenos días:\n\nNecesitamos confirmación de stock para el pedido 2026-4429 (6 equipos) antes de las 16:00 de hoy.\n\nQuedamos a la espera.\nMarta",
        datetime(2026, 11, 16, 14, 10), Category.PEDIDO, Priority.ALTA,
    ),
    _message(
        "MSG-1029", "Pablo Ortega", "pablo@innovatek.es",
        "Seguimiento de la reunión del martes",
        "Hola:\n\nGracias por la reunión del martes. Os remito el resumen de los puntos que comentamos y quedamos pendientes de la propuesta oficial.\n\nUn saludo,\nPablo",
        datetime(2026, 11, 16, 11, 25), Category.COMERCIAL, Priority.BAJA,
    ),
    _message(
        "MSG-1028", "Sergio Peña", "sergio@atencion-al-cliente.es",
        "Validación de teléfonos internacionales",
        "Hola:\n\nHemos detectado que el formulario de contacto no acepta números con prefijo internacional. Sería conveniente revisar la validación.\n\nGracias,\nSergio",
        datetime(2026, 11, 15, 16, 40), Category.INCIDENCIA, Priority.MEDIA,
    ),
    _message(
        "MSG-1027", "Elena Vidal", "elena@soporte-plus.es",
        "Consulta sobre contrato de mantenimiento",
        "Buenos días:\n\n¿Podríais aclararme qué tareas incluye el contrato de mantenimiento y cuál es el tiempo de respuesta contratado?\n\nGracias,\nElena",
        datetime(2026, 11, 15, 10, 5), Category.SOPORTE, Priority.MEDIA,
    ),
    _message(
        "MSG-1026", "Talent Bridge", "contacto@talentbridge.es",
        "Ampliación del equipo de soporte",
        "Hola:\n\nProponemos incorporar dos perfiles senior al equipo de soporte. El coste estimado es de 7.900 € mensuales y necesitaríamos validación antes del 24 de noviembre.\n\nSaludos,\nTalent Bridge",
        datetime(2026, 11, 14, 12, 0), Category.VENTAS, Priority.ALTA,
    ),
    _message(
        "MSG-1025", "Observatorio Digital", "news@observatoriodigital.es",
        "Resumen mensual de automatización",
        "En este número: tendencias de IA local, buenas prácticas de privacidad y agenda de eventos para diciembre.",
        datetime(2026, 11, 13, 8, 30), Category.INFORMATIVO, Priority.BAJA,
    ),
]


ACTIVITY_EVENTS: list[ActivityEvent] = [
    ActivityEvent(id="ACT-1", kind="sync", title_key="activity.event.sync", created_at=datetime(2026, 11, 21, 10, 45)),
    ActivityEvent(id="ACT-2", kind="analyze", title_key="activity.event.analyze", created_at=datetime(2026, 11, 21, 10, 43)),
    ActivityEvent(id="ACT-3", kind="quota", title_key="activity.event.quota", created_at=datetime(2026, 11, 21, 9, 20)),
    ActivityEvent(id="ACT-4", kind="provider", title_key="activity.event.provider", created_at=datetime(2026, 11, 21, 9, 0)),
    ActivityEvent(id="ACT-5", kind="connect", title_key="activity.event.connect", created_at=datetime(2026, 11, 20, 18, 10)),
    ActivityEvent(id="ACT-6", kind="analyze", title_key="activity.event.analyze", created_at=datetime(2026, 11, 20, 17, 55)),
]
