/**
 * Los datos del tablero, tipados. Se importan en tiempo de compilación desde
 * public/data/*.json, que es lo que escribe scripts/exportar_tablero.py desde los CSV del
 * repo. No hay fetch ni API: el sitio es HTML estático y las cifras no cambian solas.
 *
 * Los mismos archivos quedan servidos en /data/*.json para que cualquiera los baje crudos.
 */
import degradacionJson from "@/public/data/degradacion.json";
import filtroJson from "@/public/data/filtro.json";
import paradasJson from "@/public/data/paradas.json";
import stintJson from "@/public/data/stint.json";
import temporadasJson from "@/public/data/temporadas.json";
import validacionJson from "@/public/data/validacion.json";

export type Compuesto = "SOFT" | "MEDIUM" | "HARD" | "INTERMEDIATE";

export const COLOR: Record<Compuesto, string> = {
  SOFT: "#e8442f",
  MEDIUM: "#e8b931",
  HARD: "#dfe4ea",
  INTERMEDIATE: "#41b65c",
};

export const NOMBRE: Record<Compuesto, string> = {
  SOFT: "Soft",
  MEDIUM: "Medium",
  HARD: "Hard",
  INTERMEDIATE: "Intermediate",
};

// Los JSON van en español como el resto del repo; el sitio publico va en ingles, asi que el
// titulo de cada conjunto se traduce aqui por su clave estable (`nombre`), no por el texto.
export const TITULO_FILTRO: Record<string, string> = {
  eleccion: "Choosing the threshold (2024\u20132025)",
  confirmacion: "Confirmation (2026, no part in choosing it)",
  todas: "All three seasons",
};

export interface Carrera {
  circuito: string;
  pais: string;
  fecha: string;
  vueltas: number;
  limpias: number;
  porcentaje: number;
  lluvia: boolean;
  paradas: number;
  neutralizadas: number;
}

export interface Temporada {
  year: number;
  carreras: number;
  vueltas: number;
  limpias: number;
  porcentaje_limpias: number;
  motivos: Record<string, number>;
  carreras_detalle: Carrera[];
}

export interface Ajuste {
  pendiente_neta: number;
  error: number;
  intervalo: number[] | null;
  vueltas: number;
  stints: number;
  pilotos: number;
  carreras: number;
}

export interface PuntoCurva {
  edad: number;
  delta: number;
  vueltas: number;
}

export interface BloqueCompuesto {
  compuesto: Compuesto;
  total: Ajuste | null;
  por_temporada: (Ajuste & { year: number })[];
  curva: PuntoCurva[];
}

export interface Signo {
  gana: number;
  de: number;
  p: number | null;
}

export interface ValidacionCompuesto {
  compuesto: Compuesto;
  carreras: number;
  errores: Record<"sin_degradacion" | "calendario" | "circuito" | "encogido", number>;
  piso_de_ruido: number;
  peso_al_circuito: number;
  calendario_vs_nada: Signo;
  circuito_vs_calendario: Signo;
}

export interface FilaValidacion {
  circuito: string;
  year: number;
  compuesto: Compuesto;
  pendiente_observada: number | null;
  pendiente_calendario: number | null;
  pendiente_circuito: number | null;
  ganador: string;
  error_sin_degradacion: number | null;
  error_calendario: number | null;
  error_circuito: number | null;
  error_encogido: number | null;
}

export interface Distribucion {
  paradas: number;
  mediana_seg: number;
  promedio_seg: number;
  p25_seg: number;
  p75_seg: number;
  minimo_seg: number;
  maximo_seg: number;
}

export interface CircuitoParada {
  circuito: string;
  mediana: number;
  paradas: number;
}

export interface LadoTrafico {
  paradas: number;
  ganancia_por_vuelta: number;
}

export interface Trafico {
  umbral_segundos: number;
  con_gap_medido: number;
  en_trafico: LadoTrafico;
  a_pista_libre: LadoTrafico;
}

export interface FilaFiltro {
  compuesto: Compuesto;
  desacuerdo_viejo: number;
  desacuerdo_nuevo: number;
  gana: number;
  de: number;
  p: number | null;
}

export interface ConjuntoFiltro {
  nombre: string;
  titulo: string;
  years: number[];
  carreras: number;
  vueltas: number;
  limpias_viejo: number;
  limpias_nuevo: number;
  por_compuesto: FilaFiltro[];
}

export const temporadas = temporadasJson as unknown as {
  por_temporada: Temporada[];
  carreras: number;
  vueltas: number;
  limpias: number;
  porcentaje_limpias: number;
  motivos: Record<string, number>;
  exceso_de_ritmo: number;
};

export const degradacion = degradacionJson as unknown as {
  por_compuesto: Record<Compuesto, BloqueCompuesto>;
  nota: string;
};

export const validacion = validacionJson as unknown as {
  por_compuesto: ValidacionCompuesto[];
  filas: number;
  carreras: number;
  circuitos: number;
  vueltas: number;
  stints: number;
  sin_otra_edicion: number;
  ganadores: Record<string, number>;
  detalle: FilaValidacion[];
};

export const paradas = paradasJson as unknown as {
  paradas: number;
  medibles: number;
  porcentaje_medible: number;
  en_carrera_normal: number;
  bajo_neutralizacion: number;
  costo_mediano: number;
  costo_mediano_bajo_neutralizacion: number;
  diferencia_con_lane_duration: number;
  por_circuito: CircuitoParada[];
  perfil: Record<"entrada" | "salida" | "calentamiento", Distribucion>;
  trafico: { normal: Trafico; apretado: Trafico };
  amortizacion: { vueltas: number; a_pista_libre: number; en_trafico: number };
  motivos_no_calculable: Record<string, number>;
};

export const filtro = filtroJson as unknown as {
  regla_vieja: string;
  regla_nueva: string;
  particiones: number;
  juez: string;
  conjuntos: ConjuntoFiltro[];
};

export const stint = stintJson as unknown as {
  circuito: string;
  year: number;
  piloto: number;
  compuesto: Compuesto;
  pendiente: number | null;
  error: number | null;
  vueltas: { edad: number; tiempo: number }[];
};

export const REPO = "https://github.com/thomaszambrano/F1";

/** Un número con signo explícito: en degradación el signo ES el resultado. */
export const conSigno = (v: number, d = 4) => (v >= 0 ? "+" : "−") + Math.abs(v).toFixed(d);

export const miles = (n: number) => n.toLocaleString("en-US");
