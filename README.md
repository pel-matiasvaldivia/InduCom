# Inducom

Sitio, tienda y sistema de taller para la venta, reparación y seguimiento de equipos y herramientas para frigoríficos.

## Puesta en marcha

Requiere Docker con Compose v2.

```bash
./init-env.sh
```

Crea `.env` con claves aleatorias y muestra el usuario y la contraseña del administrador.

```bash
docker compose up -d --build
```

- Sitio y tienda: <http://localhost:8080>
- Panel interno: <http://localhost:8080/panel/>
- Portal del cliente: <http://localhost:8080/mi-cuenta/>

Para probar con datos ficticios (sólo en una base vacía):

```bash
docker compose exec web python manage.py seed_demo --password "ElegiUnaClave"
```

Crea los usuarios `ventas@demo.example`, `tecnico@demo.example` y `cliente@demo.example`.

## Qué incluye

| Área | Funciones |
| --- | --- |
| Sitio y tienda | Portada, catálogo nuevo y reacondicionado, carrito y pedido, precio con y sin IVA, consultas |
| Equipos | Código `IND-000000` y QR por unidad, etiquetas de 70 × 35 mm, historial, garantía, planta y sector |
| Mantenimiento | Planes con tareas periódicas, agenda, avisos por correo y en la cuenta, órdenes preventivas |
| Taller | Órdenes de servicio, estados, técnico, repuestos y mano de obra, fotos y PDF como soporte |
| Presupuestos | De venta o reparación, PDF, aprobación en línea, conversión en pedido o carga en la orden |
| Clientes | Cartera por vendedor, contactos, plantas, acceso al portal por invitación |
| Depósito | Existencias con libro de movimientos, stock mínimo, unidades serializadas, repuestos compatibles |
| Envíos | Ingreso y salida, transporte y guía, hitos, enlace público de seguimiento |

### Roles

- **Administración**: todo, incluidos usuarios, correos y datos de la empresa.
- **Ventas**: clientes, presupuestos, pedidos, catálogo, y todo lo del taller.
- **Técnico**: órdenes, equipos, planes, stock y envíos. No ve clientes, pedidos ni la gestión de presupuestos.
- **Cliente**: sólo sus equipos, órdenes, presupuestos y pedidos.

### Primeros pasos en el panel

1. **Empresa**: datos fiscales, contacto, datos bancarios, días de aviso y de garantía.
2. **Categorías**, **Marcas** y **Planes** de mantenimiento.
3. **Productos**: marcá «se controla por unidad» en máquinas y herramientas con número de serie; después ingresá las unidades. Los repuestos van por cantidad.
4. **Clientes** y **Equipos**: registrá los equipos que los clientes ya tienen, imprimí la etiqueta y enviales la invitación al portal.

### Reglas que conviene conocer

- Los precios se cargan **netos**; el sistema suma el IVA.
- Confirmar un pedido **reserva** stock. Al entregarlo, cada equipo pasa al cliente con su garantía y su plan.
- Cargar un repuesto en una orden lo **descuenta** del stock; quitarlo lo devuelve.
- Una orden no puede quedar lista ni entregada sin completar «Trabajo realizado».
- Las tareas de mantenimiento marcadas renuevan su vencimiento al entregar la orden.
- Quien se registra en la tienda **no** se une solo a un cliente existente, aunque use el mismo correo o CUIT. El equipo recibe un aviso y decide.
- El QR muestra el equipo y su mantenimiento, no el propietario ni los trabajos.

## Producción

En `.env`:

```ini
SITE_URL=https://inducom.com.ar
ALLOWED_HOSTS=inducom.com.ar,localhost
SITE_ADDRESS=inducom.com.ar
HTTP_PORT=80
HTTPS_PORT=443
EMAIL_HOST=...
```

Caddy obtiene y renueva el certificado HTTPS si el dominio apunta al servidor y los puertos 80 y 443 están abiertos.
Definí `SITE_URL` **antes de imprimir etiquetas**: queda grabada en los QR.

Sin `EMAIL_HOST` los correos no salen, sólo se escriben en el log del worker. Para probarlos en local, poné en `.env` `EMAIL_HOST=mailpit`, `EMAIL_PORT=1025` y `EMAIL_USE_TLS=false`, y levantá la casilla de prueba (<http://localhost:8025>):

```bash
docker compose --profile dev up -d
```

### Mercado Pago

El cliente puede pagar en línea sus pedidos y las reparaciones listas o entregadas. Paga en el sitio de Mercado Pago (Checkout Pro); acá no se guardan datos de tarjetas. Hace falta el sitio publicado con HTTPS.

1. En [Tus integraciones](https://www.mercadopago.com.ar/developers/panel/app) creá una aplicación con **Checkout Pro**.
2. En **Webhooks > Configurar notificaciones**, cargá `https://inducom.com.ar/pagos/mercadopago/aviso/` y elegí el evento **Pagos**.
3. Copiá en `.env` el Access Token (`MP_ACCESS_TOKEN`) y la clave secreta de esos webhooks (`MP_WEBHOOK_SECRET`).
4. Aplicá los cambios:

```bash
docker compose up -d
```

Probá primero con las cuentas y tarjetas de prueba de Mercado Pago. Con las dos claves cargadas aparece el botón de pago; si falta una, la tienda sigue con transferencia o a convenir.

- El pago se acredita solo y confirma el pedido cuando cubre el total.
- Las devoluciones y contracargos quedan como un renglón negativo y avisan al equipo. **No** cancelan el pedido: eso lo decidís vos.
- Las devoluciones se hacen desde Mercado Pago, no desde el panel.

### Copias de seguridad

Base de datos:

```bash
docker compose exec -T db pg_dump -U inducom inducom | gzip > inducom-$(date +%F).sql.gz
```

Fotos y soportes:

```bash
docker compose exec -T web tar czf - -C /data . > archivos-$(date +%F).tar.gz
```

## No incluido

- Factura electrónica de ARCA: los presupuestos y órdenes no son comprobantes fiscales.
- Precios en dólares: el sistema trabaja sólo en pesos.
- Mensajes automáticos por WhatsApp: los avisos van por correo y en la cuenta.

## Desarrollo

Django 5.2, PostgreSQL 17, WeasyPrint y Caddy. Las reglas de negocio están en los `services.py` de cada app; las vistas no modifican stock ni estados directamente.

| Servicio | Función |
| --- | --- |
| `proxy` | Caddy: HTTPS y fotos públicas |
| `web` | Aplicación; al iniciar migra la base |
| `worker` | Envía la cola de correos y, desde las 8 h, corre las revisiones diarias |
| `db` | PostgreSQL |

Tests:

```bash
docker compose exec web python manage.py test tests
```

Ejecutar ahora las revisiones diarias:

```bash
docker compose exec web python manage.py daily
```
