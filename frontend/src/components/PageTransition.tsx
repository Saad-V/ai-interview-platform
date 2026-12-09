import { type ReactNode } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useLocation, type Location } from 'react-router-dom';

interface PageTransitionProps {
  children: (location: Location) => ReactNode;
}

export default function PageTransition({ children }: PageTransitionProps) {
  const location = useLocation();

  return (
    <AnimatePresence mode="wait">
      <motion.div
        key={location.pathname}
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -20, pointerEvents: 'none' }}
        transition={{ duration: 0.3, ease: 'easeInOut' }}
      >
        {children(location)}
      </motion.div>
    </AnimatePresence>
  );
}
