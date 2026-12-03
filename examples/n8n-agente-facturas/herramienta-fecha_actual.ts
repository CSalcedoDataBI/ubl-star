import { Tool } from '@n8n/agents';
import { z } from 'zod';

// Cambia la zona horaria si tus facturas no son de Colombia.
const ZONA = 'America/Bogota';

export default new Tool('fecha_actual')
	.description('Devuelve la fecha y hora actuales en la zona horaria de las facturas. Llámala antes de interpretar "este mes", "este año" o un mes sin año.')
	.input(z.object({}))
	.handler(async () => new Date().toLocaleString('sv-SE', { timeZone: ZONA }));
