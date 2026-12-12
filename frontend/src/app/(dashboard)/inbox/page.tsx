'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'

export default function InboxRedirect() {
  const router = useRouter()

  useEffect(() => {
    void router.push('/socials?tab=inbox')
  }, [router])

  return null
}
