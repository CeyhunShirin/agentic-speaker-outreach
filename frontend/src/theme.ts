import { alpha, createTheme } from '@mui/material/styles'

export const palette = {
  navy: '#111C44',
  blue: '#4059D8',
  coral: '#F97358',
  mint: '#2FBF9B',
  amber: '#F5A524',
  canvas: '#F5F7FB',
  inkMuted: '#68738D',
}

export const theme = createTheme({
  palette: {
    mode: 'light',
    primary: { main: palette.blue, dark: '#2D43BD', light: '#E9ECFF' },
    secondary: { main: palette.coral },
    success: { main: palette.mint },
    warning: { main: palette.amber },
    background: { default: palette.canvas, paper: '#FFFFFF' },
    text: { primary: palette.navy, secondary: palette.inkMuted },
  },
  typography: {
    fontFamily: 'Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    h1: { fontSize: '2rem', lineHeight: 1.18, fontWeight: 760, letterSpacing: '-0.035em' },
    h2: { fontSize: '1.42rem', lineHeight: 1.25, fontWeight: 750, letterSpacing: '-0.02em' },
    h3: { fontSize: '1.1rem', lineHeight: 1.3, fontWeight: 700 },
    button: { textTransform: 'none', fontWeight: 700 },
  },
  shape: { borderRadius: 14 },
  components: {
    MuiCssBaseline: {
      styleOverrides: {
        body: { minWidth: 320 },
        '*': { boxSizing: 'border-box' },
        '::selection': { background: alpha(palette.blue, 0.2) },
      },
    },
    MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
    MuiCard: {
      styleOverrides: {
        root: {
          border: '1px solid #E9ECF4',
          boxShadow: '0 8px 30px rgba(17, 28, 68, 0.055)',
        },
      },
    },
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: { root: { borderRadius: 10, paddingInline: 16 } },
    },
    MuiOutlinedInput: {
      styleOverrides: { root: { borderRadius: 10, background: '#fff' } },
    },
    MuiChip: { styleOverrides: { root: { fontWeight: 700, borderRadius: 8 } } },
    MuiTableCell: { styleOverrides: { head: { color: palette.inkMuted, fontWeight: 700, background: '#FAFBFD' } } },
  },
})
