import { z } from 'zod'

// Our CSP forbids eval; jitless stops zod probing `new Function` (which the browser reports as a CSP violation).
z.config({ jitless: true })

export { z }
