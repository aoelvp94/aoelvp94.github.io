---
title: "Airflow ya tenía AdbcHook. Solo que no usaba la carga masiva"
date: 2026-12-29
lang: es
tags: [Airflow, ADBC, Apache Arrow, Open Source]
series: "La revolución ADBC, herramienta por herramienta"
series_order: 2
translation: adbc-airflow-adbchook
excerpt: "Airflow trae AdbcHook en su provider apache-arrow, así que esperaba que las conexiones ADBC cargaran los datos en batches de Arrow. Cuando miré insert_rows, armaba batches de Arrow y después los bindeaba como filas."
draft: false
---

Airflow trae `AdbcHook` en su provider apache-arrow, así que cuando empecé a mirar ADBC en Airflow esperaba que las conexiones ADBC cargaran los datos en batches de Arrow. Después leí `insert_rows`.

## Qué hacía insert_rows

`AdbcHook.insert_rows` armaba un `RecordBatch` de Arrow por cada chunk de `commit_every`, y después lo bindeaba con `cursor.executemany`. Varios drivers ADBC ejecutan un stream bindeado una vez por fila, así que los datos entraban a Arrow y salían enseguida como filas. Ese loop de bind-insert es justo el overhead que la carga masiva existe para evitar, así que el hook pagaba la conversión a Arrow y seguía bindeando fila por fila [7]. Había un flag `fast_executemany`, pero solo seteaba `cursor.fast_executemany` dentro de `suppress(AttributeError)`, que no hacía nada [1].

El arreglo en [apache/airflow#76363](https://github.com/apache/airflow/pull/76363) manda ese flag a `cursor.adbc_ingest` en modo append y hace que `fast_executemany` sea el default. `executemany` sigue disponible con `fast_executemany=False`, y `replace=True` sigue bindeando, porque la carga masiva no puede llevar la cláusula de conflicto del dialecto — y el `replace` de Airflow significa reemplazo de filas tipo upsert, no el modo replace de ADBC que dropea y recrea la tabla [1][7]. Se mergeó el 3 de noviembre de 2026 y salió en apache-airflow-providers-apache-arrow 0.2.0 el 9 de noviembre [2].

El PR midió 1M de filas con 4 columnas contra PostgreSQL 16 [1]:

| `commit_every` | bind (`fast_executemany=False`) | ingest (`fast_executemany=True`) |
|---|---:|---:|
| 1000 | 17.99 s | 2.87 s |
| 10000 | 17.68 s | 1.11 s |

## Dónde los operadores siguen pasando por filas

Cambiar el hook ayuda a todos los que llaman a `insert_rows`, y `GenericTransfer` es uno de ellos. En el `main` actual, `GenericTransfer` sigue leyendo cada página con `source_hook.get_records(...)` y le pasa esa lista de filas de Python a `destination_hook.insert_rows(...)` [3]. Con un destino ADBC, `insert_rows` ahora vuelve a convertir esas filas en un `RecordBatch` y lo carga con la carga masiva [4]. La escritura se aceleró, y del lado de la lectura se siguen materializando filas en Python.

Esa es la parte que quería medir, así que armé [airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) [5]. Corre Airflow 3.3.2 con PostgreSQL 18 y compara libpq, ODBC y ADBC sobre el mismo servidor, con el mismo SQL y 1,000,000 de filas. Estas corridas usaron el provider apache-arrow 0.1.1, antes de #76363 [5].

`GenericTransfer` de stock, N=1,000,000 [5]:

| Camino | Tiempo |
|---|---:|
| `GenericTransfer` de stock, libpq | 14.320 s |
| `GenericTransfer` de stock, ADBC | 28.443 s |
| `GenericTransfer` de stock, ODBC | 60.513 s |
| `AdbcArrowTransfer` (escribe con `adbc_ingest`) | ~3.4–4.2 s |
| `CapabilityGenericTransfer`, Arrow en las dos puntas | 2.765 s |

`SQLExecuteQueryOperator` con `INSERT...SELECT` quedó entre 2.6 y 2.9 s en las tres conexiones, porque ese trabajo pasa adentro de la base [5]. El protocolo cliente importa cuando es el worker el que mueve los datos.

`AdbcArrowTransfer` es un operador local chico que escribe el destino con `adbc_ingest`. `CapabilityGenericTransfer` va un paso más allá: agregué dos protocolos locales, `RecordBatchReadable` y `RecordBatchWritable`, y cuando los dos hooks los soportan, el helper pasa RecordBatches en streaming del origen al destino. Si no, vuelve a `get_records` e `insert_rows` [5]. Con Arrow en las dos puntas tardó 2.765 s, 11.35× más rápido que el `GenericTransfer` de stock sobre ADBC en esa corrida [5]. Después de cada carga chequeé `COUNT(*)` y un md5 ordenado contra el origen, y las copias coincidieron [5]. Fuera de Airflow, el mismo patrón es pasarle el `fetch_record_batch()` de una conexión ADBC al `adbc_ingest` de otra; la introducción a ADBC de Hoyt Emerson tiene un ejemplo de Postgres a DuckDB [8].

```chart
title: Mover 1,000,000 de filas entre tablas de Postgres en Airflow
bars:
  - label: GenericTransfer de stock, ADBC · 28.443 s
    value: 28.443
    color: gray
  - label: GenericTransfer de stock, libpq · 14.320 s
    value: 14.320
    color: gray
  - label: AdbcArrowTransfer · 3.409 s
    value: 3.409
  - label: CapabilityGenericTransfer, Arrow en las dos puntas · 2.765 s
    value: 2.765
    color: green
note: README de airflow-adbc-vs-odbc-bench, N=1e6, provider apache-arrow 0.1.1
```

A nivel hook, el mismo repo compara inserciones y lecturas masivas en Postgres: 18.005 s vs 2.082 s en inserciones (8.65x), y 0.960 s vs 0.426 s en lecturas (2.25x). En un archivo DuckDB, las inserciones pasaron de 622.421 s con `executemany` a 0.658 s con carga Arrow [5].

## La memoria queda atada al batch

En [airflow-generic-transfer-contract-demo](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo), mi prototipo de un operador de transferencia genérico armado sobre contratos de hooks, chequeé si los batches de Arrow encajaban en ese contrato. Con 1,000,000 de filas, Arrow de punta a punta tardó 0.543 s, y el pico de memoria pasó de 79.7 MB antes de la transferencia a 94.5 MB después. Convertir esos mismos datos Arrow a filas y después escribirlos tardó 0.549 s, con la memoria pasando de 79.8 MB a 344.1 MB [6]. `GenericRecordTransfer` pasó los batches en streaming sin saber que eran Arrow [6]. Con los batches pasando en streaming, la memoria sigue el tamaño del batch, no el de la tabla [7].

## Lo que me gustaría ver después

La descripción de #76363 ya nombra el paso siguiente: protocolos de lectura y escritura Arrow en `common.sql` para que `GenericTransfer` pueda mover RecordBatches de punta a punta [1]. El prototipo de capabilities es mi boceto de eso. Encaja con la dirección de AIP-132, que lleva la lógica de transferencia a los hooks detrás de un operador genérico, y el demo de contratos muestra que un contrato orientado a batches puede transportar Arrow sin casos especiales.

Otro cambio chico que me gustaría es que `AdbcHook` acepte el nombre de un driver instalado con `dbc`, como `postgresql`; hoy espera el nombre de un paquete de Python como `adbc_driver_postgresql` [4][9].

Por ahora, la lección práctica que me llevo es mirar qué hace el operador con la conexión. Una conexión ADBC ayuda una vez que el código que está encima lee y escribe batches.

Sigue: [De filas a Arrow al leer: Superset, JupySQL y DBeaver](de-filas-a-arrow-al-leer.md).

## Referencias

- [1] [apache/airflow#76363: Use bulk ingest in AdbcHook.insert_rows when fast_executemany is set](https://github.com/apache/airflow/pull/76363) — mergeado el 3 de noviembre de 2026.
- [2] [Changelog de apache-airflow-providers-apache-arrow](https://airflow.apache.org/docs/apache-airflow-providers-apache-arrow/stable/changelog.html) — 0.2.0, 9 de noviembre de 2026.
- [3] [Código de GenericTransfer, apache/airflow](https://github.com/apache/airflow/blob/main/providers/common/sql/src/airflow/providers/common/sql/operators/generic_transfer.py) — `get_records` en el origen, `insert_rows` en el destino.
- [4] [Código de AdbcHook, apache/airflow](https://github.com/apache/airflow/blob/main/providers/apache/arrow/src/airflow/providers/apache/arrow/hooks/adbc.py) — `insert_rows` convierte las filas en `RecordBatch` y las carga con la carga masiva por default.
- [5] [README de aoelvp94/airflow-adbc-vs-odbc-bench](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench) — matriz de operadores y tiempos de la Fase 2 medidos el 3 de noviembre de 2026, y [BENCHMARK.md](https://github.com/aoelvp94/airflow-adbc-vs-odbc-bench/blob/main/BENCHMARK.md).
- [6] [aoelvp94/airflow-generic-transfer-contract-demo](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo) — README, "Arrow/ADBC fit check", y [benchmarks/results/BENCH_ADBC.md](https://github.com/aoelvp94/airflow-generic-transfer-contract-demo/blob/main/benchmarks/results/BENCH_ADBC.md), capturado el 19 de noviembre de 2026.
- [7] Matthew Topol, *In-Memory Analytics with Apache Arrow*, 2nd ed., Packt, 2024, cap. 8, pp. 276, 288–289.
- [8] [ADBC: An Intro to NextGen Database Connections](https://thefulldatastack.substack.com/p/adbc-an-intro-to-nextgen-database) — Hoyt Emerson, The Full Data Stack, 15 de enero de 2026. Hecho en colaboración con Columnar.
- [9] [Documentación de dbc](https://docs.columnar.tech/dbc/) — la herramienta de línea de comandos de Columnar para instalar drivers ADBC.
