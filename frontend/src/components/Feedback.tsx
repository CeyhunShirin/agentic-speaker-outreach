import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material'
import InboxOutlinedIcon from '@mui/icons-material/InboxOutlined'
import RefreshRoundedIcon from '@mui/icons-material/RefreshRounded'

export function LoadingBlock({ label = 'Veriler yükleniyor…' }: { label?: string }) {
  return <Box sx={{ minHeight: 240, display: 'grid', placeItems: 'center', color: 'text.secondary' }}><Box sx={{ textAlign: 'center' }}><CircularProgress size={30} /><Typography sx={{ mt: 1.5 }} variant="body2">{label}</Typography></Box></Box>
}

export function ErrorBlock({ error, retry }: { error: unknown; retry?: () => void }) {
  const message = error instanceof Error ? error.message : 'Veriler alınırken beklenmeyen bir hata oluştu.'
  return <Alert severity="error" action={retry ? <Button color="inherit" size="small" startIcon={<RefreshRoundedIcon />} onClick={retry}>Yenile</Button> : undefined}>{message}</Alert>
}

export function EmptyBlock({ title = 'Henüz kayıt yok', description, action }: { title?: string; description?: string; action?: React.ReactNode }) {
  return <Box sx={{ py: 7, px: 2, display: 'grid', justifyItems: 'center', textAlign: 'center' }}>
    <Box sx={{ width: 54, height: 54, borderRadius: 3, bgcolor: 'primary.light', color: 'primary.main', display: 'grid', placeItems: 'center', mb: 2 }}><InboxOutlinedIcon /></Box>
    <Typography variant="h3">{title}</Typography>
    {description && <Typography color="text.secondary" sx={{ mt: .75, maxWidth: 450 }}>{description}</Typography>}
    {action && <Box sx={{ mt: 2 }}>{action}</Box>}
  </Box>
}
