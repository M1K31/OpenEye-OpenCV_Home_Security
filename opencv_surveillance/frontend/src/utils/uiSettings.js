// Copyright (c) 2026 Smart Industries LLC (Mikel Smart)
// This file is part of OpenEye-OpenCV_Home_Security

/**
 * Apply the saved accessibility settings to the whole page.
 *
 * Each class is set both ways. Only adding them meant a setting turned off
 * stayed on until the page was reloaded.
 */
export function applyUiSettings(settings) {
  const classes = document.documentElement.classList;
  classes.toggle('reduce-motion', settings?.reduce_motion === true);
  classes.toggle('use-8pt-grid', settings?.use_8pt_grid === true);
  classes.toggle('enhanced-touch-targets', settings?.enhanced_touch_targets === true);
  classes.toggle('hide-focus-indicators', settings?.show_focus_indicators === false);
}
