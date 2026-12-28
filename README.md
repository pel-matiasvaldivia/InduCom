# Inducom

Sitio, tienda y sistema de taller para la venta, reparación y seguimiento de equipos y herramientas para frigoríficos.

## Puesta en marcha

Requiere Docker con Compose v2.

```bash
./init-env.sh
```

Crea `.env` con claves aleatorias y muestra el usuario y la contraseña del administrador.

```bash
docker compose up -d
```

Usa la imagen que construye y publica GitHub Actions; nada se compila localmente. Para actualizarla: `docker compose pull` y otra vez `docker compose up -d`. Sólo para desarrollar con cambios propios se compila, con:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
```

- Sitio y tienda: <http://localhost:8080>
- Panel interno: <http://localhost:8080/panel/>
- App del taller: <http://localhost:8080/taller/>
- Portal del cliente: <http://localhost:8080/mi-cuenta/>

Para probar con datos ficticios (sólo en una base vacía):

```bash
docker compose exec web python manage.py seed_demo
```

Para ver sólo la tienda con fotos, sin usuarios ni clientes ficticios, hay cuatro productos de ejemplo que después se pueden quitar con `--borrar`:

```bash
docker compose exec web python manage.py ejemplos_tienda
```

La contraseña de los usuarios la muestra `seed_demo` (o elegila con `--password`). Crea los usuarios `ventas@demo.example`, `contable@demo.example`, `tecnico@demo.example` y `cliente@demo.example`.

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

| Rol | Dónde trabaja | Qué puede hacer |
| --- | --- | --- |
| **Superadmin** | Panel y app del taller | Todo, incluidos usuarios, correos y datos de la empresa |
| **Administrativo contable** | Panel | Facturación, cobros y pedidos. Consulta las órdenes de servicio sin modificarlas |
| **Ventas** | Panel y app del taller | Clientes, presupuestos, pedidos, catálogo, stock, envíos y taller |
| **Técnico** | Sólo la app del taller | Ingreso de equipos, órdenes, mantenimientos, fotos y repuestos usados. No ve importes |
| **Cliente** | Portal | Sólo sus equipos, órdenes, presupuestos y pedidos |

Los usuarios se crean en **Panel > Usuarios**. El sistema no permite quedarse sin un superadmin activo.

### App del taller

Está en `/taller/` y se instala en el teléfono: en Android, desde el menú con el nombre del usuario > **Instalar en este teléfono**; en iPhone, en Safari, **Compartir > Agregar a inicio**. Necesita el sitio publicado con HTTPS.

- Escanea el QR del equipo con la cámara o lo busca por código, serie o cliente.
- **Sin señal** se abren las órdenes propias y el ingreso de equipos; lo que se carga, con fotos, queda en el teléfono y se envía solo al volver la conexión. Hay que abrir la app para que envíe.
- Si dos personas cambian el mismo texto, el segundo envío se rechaza con un aviso en lugar de pisar al primero.
- El técnico no aprueba, presupuesta ni cancela: eso es de la oficina.

### Distancia y flete

En **Panel > Empresa** se carga la ubicación del taller y la tarifa: precio por km, cargo fijo y mínimo, sin IVA y por tramo de ida. Con eso cada cliente y cada planta muestran la distancia y el costo estimado, y se puede agregar el flete a presupuestos, órdenes y pedidos.

- La posición del cliente sale de su enlace de Google Maps o, si no lo tiene, de la localidad y provincia, mediante Georef (servicio público del Estado; sólo recibe esos dos datos).
- La distancia es **estimada**: línea recta más 20 %. Con sierras de por medio puede quedar corta. Para la exacta, abrí «Ver ruta en Google Maps» y cargá los kilómetros en la ficha.
- La calificación y la cantidad de reseñas de Google se cargan a mano en Empresa; no se actualizan solas.

### Facturación

Reúne los pedidos y las órdenes de servicio listas o entregadas, con lo facturado, lo cobrado y el saldo. Las facturas y notas de crédito se emiten en ARCA y se **registran** acá, con su PDF si se quiere. La lista se descarga como planilla.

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

### Desplegar en un VPS sin compilar

En cada cambio, GitHub Actions construye la imagen, levanta el sistema completo, corre los tests y, si todo pasa, la publica en `ghcr.io/pel-matiasvaldivia/inducom`. El servidor sólo la descarga (arquitectura amd64). Requisitos: Docker con Compose v2 y el dominio apuntando al servidor.

**Primera instalación**, en el VPS:

```bash
git clone --depth 1 https://github.com/pel-matiasvaldivia/InduCom.git /opt/inducom
```

```bash
cd /opt/inducom && ./init-env.sh
```

Completá en `.env` la dirección del sitio (el bloque de arriba) y después:

```bash
./desplegar.sh
```

Si la descarga da `denied` o `unauthorized`, la imagen está privada: hacela pública en GitHub (perfil > **Packages** > `inducom` > **Package settings**) o ingresá en el VPS con `docker login ghcr.io` y un token con permiso `read:packages`.

**Detrás de un túnel de Cloudflare**, usá en `.env` el bloque correspondiente de `.env.example` y apuntá el túnel a `http://localhost:8080`. Los puertos quedan sólo en `127.0.0.1`: es necesario, porque con `TRUSTED_PROXIES` se confía en la IP que informa el túnel.

**Actualizar a mano**, en el VPS:

```bash
git fetch --depth 1 origin && git reset --hard FETCH_HEAD && ./desplegar.sh
```

Esto reemplaza `compose.yaml` y `Caddyfile` por los del repositorio; `.env` y los respaldos no se tocan. Antes de actualizar guarda la base en `respaldos/` (conserva los últimos 10). Para volver a una versión anterior, indicá su etiqueta: `./desplegar.sh sha-abc1234`. Eso cambia el programa, no deshace cambios de la base; para eso está el respaldo.

**Actualizar desde GitHub.** En **Settings > Secrets and variables > Actions** cargá estos secretos:

| Secreto | Valor |
| --- | --- |
| `VPS_HOST` | IP o nombre del servidor |
| `VPS_USER` | Usuario con permiso para usar Docker y escribir en `/opt/inducom` |
| `VPS_SSH_KEY` | Clave privada SSH, creada sólo para esto |
| `VPS_KNOWN_HOSTS` | Resultado de `ssh-keyscan IP-DEL-SERVIDOR` |
| `VPS_PORT` | Sólo si no es el 22 |

Después, **Actions > Desplegar > Run workflow**. Para que se despliegue solo con cada cambio aprobado por los tests, creá la variable `DESPLIEGUE_AUTOMATICO` con valor `si`. La variable `VPS_DIR` cambia la carpeta.

### HTTPS y correo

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

- Emisión de factura electrónica de ARCA: se registran las ya emitidas, pero el sistema no las genera.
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
