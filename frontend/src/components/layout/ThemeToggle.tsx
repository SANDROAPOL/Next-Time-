import { Moon, Sun } from 'lucide-react'
import { useThemeStore } from '../../store/themeStore'

export function ThemeToggle() {
  const theme = useThemeStore((state) => state.theme)
  const toggleTheme = useThemeStore((state) => state.toggleTheme)
  const nextTheme = theme === 'dark' ? 'claro' : 'oscuro'

  return (
    <button
      aria-label={`Cambiar a tema ${nextTheme}`}
      className="icon-button theme-toggle"
      onClick={toggleTheme}
      title={`Cambiar a tema ${nextTheme}`}
      type="button"
    >
      {theme === 'dark' ? <Sun aria-hidden="true" size={18} /> : <Moon aria-hidden="true" size={18} />}
    </button>
  )
}
