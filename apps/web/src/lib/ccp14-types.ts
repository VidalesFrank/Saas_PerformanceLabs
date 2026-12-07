// CCP-14 (Codigo Colombiano de Puentes) — tipos del cliente
// Paralelo a seismic-types.ts, pero con PGA/Ss/S1 y categoria operacional.

import type { PuntoEspectro } from "./seismic-types";
export type { PuntoEspectro };

export type Ccp14SoilType = "A" | "B" | "C" | "D" | "E" | "F";
export type Ccp14OperationalCategory = "critico" | "esencial" | "otro";
export type Ccp14PerformanceZone = 1 | 2 | 3 | 4;

export interface Ccp14MunicipioInfo {
  id: string;
  nombre: string;
  departamento: string;
  PGA: number;
  Ss: number;
  S1: number;
  lat: number | null;
  lon: number | null;
  code_dane?: number | null;
}

export interface Ccp14MunicipiosStats {
  total: number;
  con_coordenadas: number;
  por_zona_desempeno: Record<string, number>;
  por_departamento: Record<string, number>;
}

export interface Ccp14SoilTypeInfo {
  id: string;
  nombre: string;
  descripcion: string;
}

export interface Ccp14OperationalCategoryInfo {
  id: Ccp14OperationalCategory;
  descripcion: string;
}

export interface Ccp14RSubstructureRow {
  id: string;
  nombre: string;
  critico: number;
  esencial: number;
  otro: number;
}

export interface Ccp14RFactors {
  subestructuras: Ccp14RSubstructureRow[];
  conexiones: Record<string, number>;
}

export interface Ccp14Params {
  As: number;
  SDs: number;
  SD1: number;
  Ts: number;
  T0: number;
  Fpga?: number | null;
  Fa?: number | null;
  Fv?: number | null;
  PGA?: number | null;
  Ss?: number | null;
  S1?: number | null;
  zona_desempeno: Ccp14PerformanceZone;
  zona_desempeno_label: string;
  operational_category: Ccp14OperationalCategory;
  soil_type?: string | null;
  periodo_retorno_anos?: number | null;
  amortiguamiento?: number | null;
}

export interface Ccp14EspectroResult {
  municipio: Ccp14MunicipioInfo | null;
  params: Ccp14Params;
  puntos: PuntoEspectro[];
}
