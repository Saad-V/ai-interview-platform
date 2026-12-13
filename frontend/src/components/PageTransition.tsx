import { useLayoutEffect, type ReactNode } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { useLocation, useNavigationType, type Location } from 'react-router-dom';

interface PageTransitionProps {
  children: (location: Location) => ReactNode;
}

export default function PageTransition({ children }: PageTransitionProps) {
  const location = useLocation();
  const navigation = useNavigationType();
  const reduceMotion = useReducedMotion();

  useLayoutEffect(() => {
    if (navigation === 'PUSH' && !location.hash) {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  }, [location.pathname, location.hash, navigation]);

  return (
    <motion.div id="page-content" tabIndex={-1}
      key={location.pathname}
      initial={reduceMotion ? false : { opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: reduceMotion ? 0 : 0.18, ease: 'easeOut' }}
    >
      {children(location)}
    </motion.div>
  );
}
