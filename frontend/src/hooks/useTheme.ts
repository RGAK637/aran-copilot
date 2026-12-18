import { useCallback, useEffect, useState } from 'react'

export type UiTheme = 'paper' | 'dusk'

const THEME_STORAGE_KEY = 'aran_copilot.ui_theme.v1'

function getInitialTheme(): UiTheme {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (saved === 'paper' || saved === 'dusk') {
      return saved
    }
  } catch {
    // Ignore storage errors
  }
  return 'paper'
}

function applyTheme(theme: UiTheme) {
  if (theme === 'dusk') {
    document.documentElement.setAttribute('data-theme', 'dusk')
  } else {
    document.documentElement.removeAttribute('data-theme')
  }
}

export function useTheme() {
  const [theme, setTheme] = useState<UiTheme>(getInitialTheme)

  useEffect(() => {
    applyTheme(theme)
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme)
    } catch {
      // Ignore storage errors
    }
  }, [theme])

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === 'paper' ? 'dusk' : 'paper'))
  }, [])

  return { theme, setTheme, toggleTheme }
}
