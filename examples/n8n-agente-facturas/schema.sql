-- schema.sql: la estructura mínima que espera la consulta de la herramienta consultar_facturas.
-- Solo estructura, sin datos. PostgreSQL 13 o superior.
-- Los archivos (XML, PDF) viven en disco; aquí solo van metadatos e importes.

CREATE TABLE categorias_fiscales (
    id           SERIAL PRIMARY KEY,
    codigo       TEXT NOT NULL UNIQUE,          -- p. ej. '05-servicios-publicos'
    nombre       TEXT NOT NULL,
    descripcion  TEXT
);

CREATE TABLE proveedores (
    id           SERIAL PRIMARY KEY,
    nit          TEXT UNIQUE,                   -- id fiscal del emisor
    nombre       TEXT NOT NULL,
    categoria_id INT REFERENCES categorias_fiscales(id),
    carpeta      TEXT                           -- subcarpeta propia dentro de su categoría (opcional)
);

CREATE TABLE documentos (
    id            BIGSERIAL PRIMARY KEY,
    ruta          TEXT NOT NULL,                -- relativa a la carpeta raíz de documentos
    sha256        CHAR(64) NOT NULL UNIQUE,     -- evita duplicados
    tipo          TEXT NOT NULL,                -- 'factura_ubl' (cargar.py) | 'factura_dian' | 'servicio_publico' | 'otro'
    anio_gravable SMALLINT,
    categoria_id  INT REFERENCES categorias_fiscales(id),
    proveedor_id  INT REFERENCES proveedores(id),
    origen        TEXT,                         -- 'correo' | 'manual' | ...
    creado_en     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE facturas (
    id                BIGSERIAL PRIMARY KEY,
    documento_id      BIGINT NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
    cufe              TEXT UNIQUE,
    numero            TEXT,
    fecha_emision     DATE NOT NULL,
    fecha_vencimiento DATE,
    subtotal          NUMERIC(14,2),
    impuesto_total    NUMERIC(14,2),            -- todos los tributos del documento
    total             NUMERIC(14,2) NOT NULL,   -- base + impuestos, antes de descuentos y subsidios
    pagadero          NUMERIC(14,2),            -- lo que se paga después de descuentos, subsidios y anticipos
    moneda            TEXT,
    orden_compra      TEXT,
    forma_pago        TEXT,                     -- DIAN: 1 contado, 2 crédito
    medio_pago_codigo TEXT,                     -- PaymentMeansCode tal cual (10, 42, 48, ZZZ…)
    medio_pago        TEXT,                     -- traducido: 'efectivo' | 'tarjeta_credito' | 'tarjeta_debito' | 'transferencia' | 'consignacion' | ...
    cuadra            BOOLEAN                   -- subtotal + impuestos - descuentos = pagadero
);
-- Las notas crédito se guardan con importes negativos.

CREATE TABLE factura_lineas (
    id              BIGSERIAL PRIMARY KEY,
    factura_id      BIGINT NOT NULL REFERENCES facturas(id) ON DELETE CASCADE,
    linea           INT NOT NULL,
    codigo          TEXT,                       -- código del concepto según el emisor
    descripcion     TEXT,
    cantidad        NUMERIC(16,4),
    unidad          TEXT,                       -- código UN/ECE tal como viene (KWH, MTQ, ZZ…)
    precio_unitario NUMERIC(16,4),
    importe         NUMERIC(14,2),              -- con signo: negativo en notas crédito
    UNIQUE (factura_id, linea)
);
CREATE INDEX factura_lineas_codigo ON factura_lineas (codigo);

-- Qué significa cada código de concepto de una línea. Lo pone el emisor, no el estándar UBL.
CREATE TABLE conceptos_proveedor (
    proveedor_nit TEXT NOT NULL,
    codigo        TEXT NOT NULL,                -- factura_lineas.codigo
    concepto      TEXT NOT NULL,                -- 'consumo' | 'cargo_fijo' | 'intereses_financiacion' | 'aseo_variable' | …
    descripcion   TEXT,
    PRIMARY KEY (proveedor_nit, codigo)
);

-- Consumo físico de servicios públicos (kWh, m3). Opcional: el XML no lo trae; lo llena tu propio lector del PDF.
CREATE TABLE consumos_servicios (
    id            BIGSERIAL PRIMARY KEY,
    documento_id  BIGINT REFERENCES documentos(id) ON DELETE SET NULL,
    proveedor_id  INT NOT NULL REFERENCES proveedores(id),
    periodo       DATE NOT NULL,                -- primer día del mes facturado
    servicio      TEXT NOT NULL,                -- 'energia' | 'acueducto' | 'alcantarillado' | 'gas' | ...
    consumo       NUMERIC(12,3),
    unidad        TEXT,                         -- 'kWh' | 'm3'
    valor         NUMERIC(14,2),
    UNIQUE (proveedor_id, periodo, servicio)
);

-- Bitácora de fallas de los flujos de n8n (la escribe un flujo de errores). Opcional.
CREATE TABLE errores_flujos (
    id            BIGSERIAL PRIMARY KEY,
    ocurrido_en   TIMESTAMPTZ NOT NULL DEFAULT now(),
    flujo_id      TEXT,
    flujo_nombre  TEXT,
    ejecucion_id  TEXT,
    nodo          TEXT,
    mensaje       TEXT NOT NULL,
    url           TEXT,
    es_prueba     BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX errores_flujos_ocurrido_en ON errores_flujos (ocurrido_en DESC);

-- Una fila por línea, con su servicio y su concepto.
CREATE VIEW v_factura_conceptos AS
SELECT f.id                                    AS factura_id,
       p.nit                                   AS proveedor_nit,
       p.nombre                                AS proveedor,
       c.codigo                                AS categoria,
       f.numero,
       f.fecha_emision,
       date_trunc('month', f.fecha_emision)::date AS mes,
       l.linea,
       CASE
           WHEN l.descripcion ILIKE '%agua%' OR l.descripcion ILIKE '%acueducto%' THEN 'acueducto'
           WHEN l.descripcion ILIKE '%alcantarillado%'                          THEN 'alcantarillado'
           WHEN l.descripcion ILIKE '%energ%'                                   THEN 'energia'
           WHEN l.descripcion ILIKE '%gas%'                                     THEN 'gas'
           WHEN l.descripcion ILIKE '%aseo%'                                    THEN 'aseo'
           ELSE lower(l.descripcion)
       END                                     AS servicio,
       l.codigo,
       COALESCE(cp.concepto, 'sin_clasificar') AS concepto,
       l.descripcion,
       l.importe
FROM factura_lineas l
JOIN facturas f            ON f.id = l.factura_id
JOIN documentos d          ON d.id = f.documento_id
LEFT JOIN proveedores p    ON p.id = d.proveedor_id
LEFT JOIN categorias_fiscales c ON c.id = d.categoria_id
LEFT JOIN conceptos_proveedor cp ON cp.proveedor_nit = p.nit AND cp.codigo = l.codigo;

-- Un recibo de servicios públicos por fila, con su plata y su consumo (accion = servicios).
CREATE VIEW v_servicios_publicos_mensual AS
WITH conceptos AS (
    SELECT factura_id,
           sum(importe) FILTER (WHERE concepto = 'consumo')                AS consumo,
           sum(importe) FILTER (WHERE concepto = 'cargo_fijo')             AS cargo_fijo,
           sum(importe) FILTER (WHERE concepto = 'intereses_financiacion') AS intereses_financiacion,
           sum(importe) FILTER (WHERE concepto = 'aseo_variable')          AS aseo_variable,
           sum(importe) FILTER (WHERE concepto = 'sin_clasificar')         AS sin_clasificar
    FROM v_factura_conceptos
    GROUP BY factura_id
),
fisico AS (
    SELECT documento_id,
           max(consumo) FILTER (WHERE servicio = 'acueducto')      AS acueducto_m3,
           max(consumo) FILTER (WHERE servicio = 'alcantarillado') AS alcantarillado_m3,
           max(consumo) FILTER (WHERE servicio = 'energia')        AS energia_kwh,
           max(consumo) FILTER (WHERE servicio = 'gas')            AS gas_m3,
           min(periodo)                                            AS periodo_consumo
    FROM consumos_servicios
    GROUP BY documento_id
)
SELECT f.id                                       AS factura_id,
       p.nit                                      AS proveedor_nit,
       p.nombre                                   AS proveedor,
       f.numero,
       f.fecha_emision,
       date_trunc('month', f.fecha_emision)::date AS mes,
       f.fecha_vencimiento,
       f.total                                    AS valor_bruto,
       f.total - f.pagadero                       AS subsidios,
       f.pagadero,
       f.impuesto_total                           AS iva,
       COALESCE(k.consumo, 0)                     AS consumo,
       COALESCE(k.cargo_fijo, 0)                  AS cargo_fijo,
       COALESCE(k.intereses_financiacion, 0)      AS intereses_financiacion,
       COALESCE(k.aseo_variable, 0)               AS aseo_variable,
       COALESCE(k.sin_clasificar, 0)              AS sin_clasificar,
       x.acueducto_m3,
       x.alcantarillado_m3,
       x.energia_kwh,
       x.gas_m3,
       x.periodo_consumo,
       x.documento_id IS NOT NULL                 AS consumo_leido,
       f.cuadra,
       d.ruta
FROM facturas f
JOIN documentos d          ON d.id = f.documento_id
JOIN categorias_fiscales c ON c.id = d.categoria_id AND c.codigo = '05-servicios-publicos'
LEFT JOIN proveedores p    ON p.id = d.proveedor_id
LEFT JOIN conceptos k      ON k.factura_id = f.id
LEFT JOIN fisico x         ON x.documento_id = d.id;

-- Totales por año gravable y categoría fiscal (accion = renta).
-- total_medio_electronico: la parte pagada con tarjeta, transferencia o consignación. Topes y condiciones de la
-- deducción cambian cada año: validarlos con la DIAN o un contador.
CREATE VIEW v_resumen_renta_anual AS
WITH docs AS (
    SELECT d.anio_gravable AS anio,
           d.categoria_id,
           count(*)                                  AS documentos,
           count(f.id)                               AS facturas,
           sum(f.subtotal)                           AS subtotal,
           sum(f.impuesto_total)                     AS impuesto_total,
           sum(f.pagadero)                           AS pagadero,
           sum(f.total)                              AS total_facturas,
           sum(f.total) FILTER (WHERE f.medio_pago IN
               ('tarjeta_credito', 'tarjeta_debito', 'transferencia', 'consignacion')) AS total_medio_electronico
    FROM documentos d
    LEFT JOIN facturas f ON f.documento_id = d.id
    GROUP BY d.anio_gravable, d.categoria_id
),
servicios AS (
    SELECT extract(year FROM cs.periodo)::smallint AS anio,
           (SELECT id FROM categorias_fiscales WHERE codigo = '05-servicios-publicos') AS categoria_id,
           sum(cs.valor) AS valor_servicios
    FROM consumos_servicios cs
    GROUP BY 1
)
SELECT COALESCE(d.anio, s.anio)                 AS anio,
       c.codigo                                 AS categoria,
       c.nombre                                 AS categoria_nombre,
       COALESCE(d.documentos, 0)                AS documentos,
       COALESCE(d.facturas, 0)                  AS facturas,
       COALESCE(d.subtotal, 0)                  AS subtotal,
       COALESCE(d.impuesto_total, 0)            AS impuesto_total,
       COALESCE(d.total_facturas, 0)            AS total_facturas,
       COALESCE(d.pagadero, 0)                  AS pagadero,
       COALESCE(d.total_medio_electronico, 0)   AS total_medio_electronico,
       COALESCE(s.valor_servicios, 0)           AS valor_servicios
FROM docs d
FULL JOIN servicios s ON s.anio = d.anio AND s.categoria_id = d.categoria_id
LEFT JOIN categorias_fiscales c ON c.id = COALESCE(d.categoria_id, s.categoria_id);

-- La acción «servicios» filtra por esta categoría. Créala con tus propias categorías, por ejemplo:
-- INSERT INTO categorias_fiscales (codigo, nombre) VALUES ('05-servicios-publicos', 'Servicios públicos');
