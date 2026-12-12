# Fase 8: foco en la grilla y experimento de grano

Independiente de las fases 6 y 7: se puede hacer antes.

## 8a. Filtro "Revisar foco" en la grilla
- El foco por foto ya se guarda en el estado (`frames[n].focus`, `FocusResult`, método 3). Los estados sin foco se llenan al reanalizar.
- Criterio: veredicto "fuera de foco" (> 9 px) o foco desparejo (`FocusResult.uneven`: un lado 1,5× peor que el otro).
- Píldora "Revisar foco (N)" al lado de "Revisar recorte", con marca en la miniatura. Las fotos sin perforaciones no entran, pero se cuentan aparte ("sin medir: N").
- La lógica del criterio va en el núcleo (sin Qt) para usarla también desde la CLI (`negconv focus` puede listar las que entran).
- Tests del criterio y de la grilla (sin ventana).

## 8b. Grano por FFT (solo experimento)
- `tools/grain_fft.py <rollo>`: no entra al producto.
- Recortes del verde crudo (sin demosaico) a resolución completa, dentro del frame detectado, en zonas de densidad media (centro y esquinas).
- Espectro radial por recorte; energía en la banda del grano contra el piso de ruido del sensor (estimado en la base sin imagen).
- Salida: CSV por foto y zona, junto a la métrica de perforaciones, y la correlación entre las dos.
- Hace falta una **serie de foco**: el mismo negativo escaneado moviendo el foco en pasos (un B/N y un color, ~7 tomas cada uno). `samples/` está todo a foco parecido (6–7 px) y no alcanza para comparar.
- Hipótesis a probar: a ~7,3 µm de film por píxel, el grano B/N probablemente se resuelve y las nubes de colorante del color quizás no.
- **No reemplaza nada hasta que se valide.** Al terminar se reportan los resultados y se decide.

## Entregado (2026-12-12)

### 8a
- `focus.needs_review` / `review_reason` (criterio), `RollSession.focus_review()` (lista + sin medir).
- Grilla: píldora "Revisar foco (N)", marca gris arriba a la izquierda ("Fuera de foco 12 px" / "Foco desparejo 5 px"), "Foco: N para revisar · sin medir: M" en la barra de estado. `negconv focus` termina con "Para revisar: …".
- Sobre `samples/` (half_size, como la app): entran 18 de 57. 7580–7583 (21–27 px) claramente; 7601–7602 por desparejo (izq. ~25 vs der. ~16 px); el resto son fotos de color de 9–13 px, en el límite. El half_size da ~1–2 px más que la resolución completa (B/N: 7–9 px contra 6–7 px): **decisión abierta** sobre si el umbral de 9 px es el correcto para el filtro.

### 8b
- `tools/grain_fft.py <rollo> [--csv] [--spectra]`: verde crudo en la grilla girada 45° (sin interpolar, Nyquist ~49 ciclos/mm de film a m = 0,54), zonas centro + esquinas, recorte más liso de densidad media, espectro radial, ratio banda (15–30 c/mm) / piso, corte (2× piso).
- Resultado sobre `samples/`: **no discrimina**. Ratio ~1,0–1,1 en casi todas las fotos, tanto a 7 px como a 21–27 px; Spearman foco ↔ ratio +0,30 (signo al revés), foco ↔ corte +0,17. Los ratios altos sueltos (7585, 7593, 7596: 2,5–5) son contenido de la escena, no grano.
- Por qué: con un borde gaussiano de 7 px (≈ 51 µm de film) la MTF a 15 c/mm es ~0,13 y a 30 c/mm ~0; el grano en esa banda ya no llega al sensor en ninguna foto de `samples/`. Con 5 px: 0,35 / 0,015; con 3 px: 0,68 / 0,22. Es coherente con la métrica de perforaciones (ninguna foto de `samples/` llega a "bien").
- Pendiente: la serie de foco, que tiene que llegar a ≤ 4 px en el centro para que haya algo que medir. Sin eso, el experimento no puede validar ni descartar la métrica.
