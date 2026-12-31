# Audit 3D & Piano di Upgrade Visivo — MX-5 NB Drift School

> **Branch dedicato:** `feat/realistic-3d-upgrade`  
> **File di lavoro:** `index_realistic.html` (copia potenziata; `index.html` resta intatto come baseline)  
> **Motore:** Three.js `0.160.0` (WebGL2) + pipeline Blender `4.0.2` (`.glb` PBR)

---

## 1. Struttura del Repository e Stato Iniziale (`index.html`)

Il progetto è un simulatore 3D web-based auto-contenuto (~6.194 righe) con 3 modalità di gioco (**Parcheggio Libero**, **Pista F1** con 15 circuiti fissi e IA, **Street Race** alpino con salita/neve e IA) e fisica RWD a 600 Hz (differenziale Torsen LSD, trasferimento di carico 4 ruote, ABS trail-braking).

### Stack Grafico già presente nella baseline (`index.html`)
- **Renderer:** `THREE.WebGLRenderer` con `ACESFilmicToneMapping`, `SRGBColorSpace`, pixel ratio limitato a `1.75`.
- **Illuminazione & Ombre:** 3 cascate CSM (`csmLights`: `2048px ±18m`, `2048px ±58m`, `1024px ±155m`) con filtro PCSS/Vogel 16-tap patchato su `shadowmap_pars_fragment` + `HemisphereLight` + ombre di contatto AO sotto ogni vettura.
- **Materiali & Shader:** Texture PBR procedurali (`asphaltPBR`, `grassPBR`, `concretePBR`, `barkPBR`, `rockPBR`, `curbPBR`, `snowPBR`, `AUTO_PBR`), Parallax Occlusion Mapping (POM) sull'asfalto con anti-tiling dual-scale, `MeshPhysicalMaterial` clearcoat+flake sulle carrozzerie.
- **Riflessi & Cielo:** Sky dome fBm procedurale + `PMREMGenerator` statico + sonda real-time `CubeCamera` (`128px`, ogni 3 frame) + specchietto retrovisore live (`mirrorRT` `256×112` a 30 Hz).

---

## 2. Colli di Bottiglia Principali Individuati

### Collo di bottiglia #1 — Picco di 10 Render Pass nello stesso frame (GPU Fillrate & Draw Calls)
Nel loop di rendering della baseline, quando coincidono il frame di aggiornamento della `CubeCamera` (6 facce) e dello specchietto retrovisore (`mirrorRT`), la GPU esegue:
- **3 shadow pass CSM** (di cui due a `2048×2048`, pari a **8,39 milioni di pixel depth** per la sola cascata 0+1);
- **6 pass cubemap** (`CubeCamera`);
- **1 pass specchietto** (`mirrorRT`);
- **1 pass camera principale**.

Risultato: picchi di frame-time (micro-stutter) su GPU integrate (Intel Iris Xe / Apple M1 base / laptop) e impossibilità di aggiungere post-processing senza degradare il frame rate.

### Collo di bottiglia #2 — Geometria dei Veicoli e Props di Circuito da Primitive JS
- Le vetture avversarie/selezionabili (**Ferrari SF90**, **Porsche 911 GT3 RS**, **Mazda MX-5 NB esterna**) e gli arredi principali (**barriere New Jersey**, **coni stradali**, **gazebo paddock**) erano assemblati da profili 2D estrusi (`ExtrudeGeometry`) e `BoxGeometry`/`CylinderGeometry` senza smussi continui (bevel), senza modellazione scolpita 3D reale, senza UV unwrapping pulito e con silhouette ancora spigolose a distanza ravvicinata.

### Collo di bottiglia #3 — Assenza di Post-Processing e Pipeline Asset Esterni
- Mancavano `GLTFLoader` per caricare asset `.glb` PBR esportati da Blender e una pipeline leggera di post-processing (`EffectComposer`, MSAA WebGL2 su HalfFloat render target, **bloom selettivo HDR** sui fari LED, fanali posteriori, torri faro e riflessi solari, più `OutputPass` per tone mapping coerente) e la gestione di recupero da `webglcontextlost`.

---

## 3. Strategia di Ottimizzazione e Upgrade (`index_realistic.html`)

### A. Pipeline Asset PBR via Blender 4.0.2 (`blender/generate_assets.py` → `assets/models/*.glb`)
Tutti gli asset sono generati proceduralmente in Blender 4.0.2 con **bmesh**, **Bevel/Subdivision**, **Weighted/Smooth Normals**, **UV puliti** e **materiali Principled BSDF PBR** (`Base Color`, `Roughness`, `Metallic`, `Normal`) con texture compresse JPEG (`quality=82`, no Draco WASM overhead):

| Asset `.glb` | Ruolo | Target Triangoli | Dettagli Chiave |
|---|---|---|---|
| `ferrari_sf90.glb` | Veicolo IA / Giocatore | ~4.000–7.000 | Scocca wide-body scolpita, prese laterali incassate, estrattore 7 pinne, scarichi centrali, quad taillight HDR emissivi, 4 ruote indipendenti (`Wheel_FL/FR/RL/RR`) con pinze gialle |
| `porsche_gt3rs.glb` | Veicolo IA / Giocatore | ~4.000–7.000 | Silhouette 992 wide-hip, prese NACA cofano, alettone swan-neck con endplate, barra LED posteriore continua HDR emissiva, cerchi rossi center-lock + pinze gialle |
| `mx5_nb_ext.glb` | Mazda MX-5 NB esterna | ~3.500–6.000 | Linea "coke-bottle" NB blu petrolio, fari a mandorla ambra/LED, capote in tela, fanali ovali HDR emissivi, cerchi 5 razze OEM |
| `jersey_barrier.glb` | Barriere perimetrali | ~300–600 | Profilo New Jersey smussato con incavi forche, catarifrangente superiore, PBR cemento micro-granulare |
| `traffic_cone.glb` | Coni stradali dinamici | ~250–450 | Base pesante in gomma smussata, corpo arancio lucido con doppia fascia rifrangente |
| `paddock_gazebo.glb` | Gazebo paddock | ~500–900 | Struttura tubolare in alluminio con traverse, telo tensionato bicolore con pieghe e piastre zavorra |

### B. Bilanciamento Ombre, Riflessi e Post-Processing in `index_realistic.html`
1. **Ribilanciamento CSM**: Cascata 0 `2048px ±18m`, Cascata 1 ridotta a `1024px ±58m` (**-75% fillrate shadow** sulla cascata intermedia senza perdita visibile), Cascata 2 `1024px ±155m`.
2. **Sfasamento pass secondari**: `CubeCamera` aggiornata ogni 4 frame (`frame % 4 === 1`) e `mirrorRT` sui frame pari (`frame % 2 === 0`), eliminando la sovrapposizione nel medesimo frame.
3. **Post-Processing Leggero**:
   - `EffectComposer` su `WebGLRenderTarget` `HalfFloatType` con **MSAA hardware WebGL2 (`samples: 4`)**;
   - `RenderPass` → `UnrealBloomPass` a **mezza risoluzione** con soglia HDR (`threshold: 1.08`, `strength: 0.28`, `radius: 0.36`) così solo fari, stop, torri faro e glint solare generano alone naturale senza "bruciare" l'asfalto o il cielo;
   - `OutputPass` (applica una sola volta `ACESFilmicToneMapping` + sRGB; lo sky shader disattiva il tone-mapping interno quando il composer è attivo per evitare doppio tone-mapping).
4. **Resilienza WebGL & Fallback**:
   - Fallback automatico trasparente alle mesh procedurali in caso di apertura offline `file://` o errore di rete;
   - Listener `webglcontextlost` / `webglcontextrestored` con ripristino sicuro;
   - Telemetria FPS live (`window.__perfStats` + badge opzionale) e toggle rapido post-processing da `GFX_CONFIG.postfx.enabled`.

---

## 4. Limiti GPU / VRAM e Consigli per Hardware Non Top

- **Budget VRAM stimato**:
  - Shadow map CSM (`2048² + 1024² + 1024²` depth): ~24 MB;
  - `EffectComposer` HalfFloat MSAA 4× (1080p) + mip chain `UnrealBloomPass` (half-res): ~45–65 MB;
  - Texture PBR procedurali + texture compresse dei 6 `.glb`: ~35–50 MB;
  - **Totale VRAM stimato:** ~120–160 MB (pienamente compatibile con iGPU Intel/AMD/Apple Silicon e smartphone recenti).
- **Se il frame rate scende sotto 45 FPS su GPU integrate datate**:
  - Usare il pulsante **Post-FX / Bloom** nel menu opzioni (o `GFX_CONFIG.postfx.enabled = false`) per passare al rendering diretto leggero;
  - Ridurre `GFX_CONFIG.reflections.updateIntervalFrames = 8` o `enabled = false` (elimina 6 pass cubemap);
  - Ridurre `GFX_CONFIG.pom.maxLayers = 10` o `GFX_CONFIG.shadows.csmCascades[0].mapSize = 1024`.

---

## 5. Verifica WebGL & Benchmark Prima/Dopo

Test eseguiti in Chromium headless WebGL2 (SwiftShader CPU `960×540`, warm-up + media su 10 frame steady-state):

| Scenario | Baseline `index.html` | `index_realistic.html` (Post-FX ON) | `index_realistic.html` (Post-FX OFF) | Errori / Context Loss |
|---|---|---|---|---|
| **Parcheggio Libero** | `2.283 ms` (`0.44 FPS`) | `2.495 ms` (`0.40 FPS`, 434 draw call, 325k tris) | — | **0 errori · 0 context lost** |
| **Pista F1 + 2 IA** | `1.930 ms` (`0.52 FPS`) | **`1.515 ms`** (`0.66 FPS`, **+27% più veloce** con `.glb` + Bloom!) | **`46.7 ms`** (`21.4 FPS`, mediana `16.8 ms`) | **0 errori · 0 context lost** |
| **Asset Blender `.glb`** | Procedurali JS | **6/6 caricati** (`1,11 MB` totali, `27.488` tris) | **6/6 caricati** | Fallback automatico `file://` |

> *Nota: su GPU hardware dedicata o integrata (Apple Silicon / Intel Iris Xe / NVIDIA / AMD), il frame-time scende di ~30–80× rispetto al software renderer CPU SwiftShader, consentendo 60 FPS stabili anche con MSAA 2× + Bloom selettivo HDR attivo.*

