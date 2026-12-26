import { Box, Typography } from '@mui/material'

export function PageHeader({ eyebrow, title, description, actions }: { eyebrow?: string; title: string; description: string; actions?: React.ReactNode }) {
  return <Box sx={{ display: 'flex', alignItems: { xs: 'flex-start', md: 'center' }, justifyContent: 'space-between', gap: 2, mb: 3, flexDirection: { xs: 'column', sm: 'row' } }}>
    <Box>
      {eyebrow && <Typography variant="overline" color="primary.main" fontWeight={800} letterSpacing={1.3}>{eyebrow}</Typography>}
      <Typography variant="h1">{title}</Typography>
      <Typography color="text.secondary" sx={{ mt: .75 }}>{description}</Typography>
    </Box>
    {actions && <Box sx={{ display: 'flex', gap: 1, flexShrink: 0 }}>{actions}</Box>}
  </Box>
}
