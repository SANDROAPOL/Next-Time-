import type { SessionUser } from '../../types/api'

/** Sube este número cuando cambie el recorrido para que todos lo vuelvan a ver. */
export const TOUR_VERSION = 1

export function tourKey(role: string): string {
  return `${role}:${TOUR_VERSION}`
}

export interface TourStep {
  /** Elemento que se resalta; sin él, la tarjeta sale al centro. */
  target?: string
  /** Pantalla donde está ese elemento. */
  route?: string
  title: string
  body: string
}

const welcome = (user: SessionUser, extra: string): TourStep => ({
  title: `Hola, ${user.name.split(' ')[0]}`,
  body: `Next Time anota solo a qué cliente se va tu tiempo mientras trabajas. ${extra}`,
})

const privacy: TourStep = {
  title: 'Lo que Next Time ve y lo que no',
  body:
    'Solo anota el programa, el título de la ventana y la página abierta. Nunca toma capturas ni lee lo que escribes. ' +
    'Puedes repetir este recorrido cuando quieras desde Ajustes.',
}

function contador(user: SessionUser): TourStep[] {
  return [
    welcome(user, 'Tú solo revisas y confirmas al final del día.'),
    {
      route: '/',
      target: '.ledger-total',
      title: 'Tu día en un número',
      body: 'Cuánto llevas hoy. Abajo ves cuánto ya confirmaste, cuánto falta revisar y cuánto quedó sin cliente.',
    },
    {
      route: '/',
      target: '.donut-card',
      title: '¿A qué cliente se fue?',
      body: 'Cada color es un cliente. Toca uno para ver solo sus bloques en la tabla.',
    },
    {
      route: '/',
      target: '.table-scroll',
      title: 'Corrige y Next Time aprende',
      body:
        'Si un bloque quedó sin cliente o con el equivocado, elígelo aquí. La próxima vez que abras esa ventana, lo asigna solo.',
    },
    {
      target: '.topbar .meeting-button',
      title: 'Llamadas y reuniones',
      body: 'Si atiendes a un cliente sin usar la computadora, inicia una reunión aquí para que ese tiempo también cuente.',
    },
    {
      route: '/',
      target: '[data-tour="cut"]',
      title: 'Cierra tu día',
      body:
        'Al terminar, cierra tu Corte de Día. Hasta entonces nadie más ve tu día. Si se te olvida, se cierra solo a las 23:59 y lo completas mañana.',
    },
    {
      target: '[data-tour="nav-/sites"]',
      title: 'Páginas y apps',
      body: 'En qué programas y páginas se fue tu tiempo: Excel, el portal del SAT, Aspel, el correo.',
    },
    privacy,
  ]
}

function coordinador(user: SessionUser): TourStep[] {
  return [
    welcome(user, 'Como coordinador, además de tu día ves el del equipo.'),
    {
      route: '/',
      target: '.ledger-total',
      title: 'Tu propio día',
      body: 'Tu tiempo también se registra. Revísalo aquí y ciérralo con tu Corte de Día como el resto del equipo.',
    },
    {
      target: '[data-tour="nav-/history"]',
      title: 'Equipo',
      body: 'Aquí está el kárdex del despacho: una tarjeta por persona.',
    },
    {
      route: '/history',
      target: '.kardex-grid',
      title: 'Abre una tarjeta',
      body: 'Al abrirla ves sus horas por cliente, lo que tiene sin cliente y cómo se repartió su día.',
    },
    {
      route: '/history',
      target: '.privacy-note',
      title: 'Sin vigilar en tiempo real',
      body: 'Solo ves los días que cada persona ya cerró. Nadie ve en vivo lo que otro tiene en pantalla.',
    },
    privacy,
  ]
}

function admin(user: SessionUser): TourStep[] {
  const steps: TourStep[] = [
    welcome(user, 'Como administrador, configuras al equipo, los clientes y las reglas.'),
    {
      route: '/history',
      target: '[data-tour="add-person"]',
      title: 'Da de alta a tu equipo',
      body:
        'Agrega a cada persona con su rol: contador, coordinador o administrador. También puedes editarla o darla de baja.',
    },
    {
      route: '/projects',
      target: '.cards-grid',
      title: 'El catálogo de clientes',
      body:
        'Entre más datos tenga cada cliente (RFC, carpetas, empresas de Aspel, palabras clave), más tiempo se asigna solo y menos queda sin cliente.',
    },
    {
      route: '/reports',
      target: '.ledger-sums',
      title: 'Rentabilidad',
      body: 'Horas por cliente contra lo que cuesta el equipo y lo que cobras. Así ves qué clientes te dejan y cuáles te cuestan.',
    },
    {
      route: '/settings',
      target: '.settings-form',
      title: 'Las reglas del motor',
      body: 'Cuántos minutos sin teclado cuentan como inactividad y cuándo se considera tiempo muerto. Solo tú puedes cambiarlos.',
    },
  ]
  if (user.default_password) {
    steps.push({
      route: '/settings',
      target: '[data-tour="password"]',
      title: 'Primero, tu contraseña',
      body: 'Estás usando la contraseña de prueba, que es pública. Cámbiala antes de cargar datos reales del despacho.',
    })
  }
  steps.push(privacy)
  return steps
}

export function stepsFor(user: SessionUser): TourStep[] {
  if (user.role === 'admin') return admin(user)
  if (user.role === 'coordinador') return coordinador(user)
  return contador(user)
}
