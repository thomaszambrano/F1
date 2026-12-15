/** Export estático: el sitio no tiene servidor, así que no hay nada que escalar ni que pagar
 *  por visita. Todas las cifras se calcularon una vez con scripts/exportar_tablero.py. */
const nextConfig = {
  output: "export",
  images: { unoptimized: true },
  trailingSlash: true,
};
export default nextConfig;
