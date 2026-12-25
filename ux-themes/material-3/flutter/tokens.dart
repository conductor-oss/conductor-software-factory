// Material 3 — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Roboto';
  static const fontSansFallback = <String>['Roboto Flex', 'Segoe UI'];
  static const fontDisplay = 'Roboto';
  static const fontDisplayFallback = <String>['Roboto Flex'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 14.0;
  static const textMd = 16.0;
  static const textLg = 22.0;
  static const textXl = 24.0;
  static const text2xl = 32.0;
  static const text3xl = 45.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 500.0;
  static const weightDisplay = 400.0;
  static const leadingTight = 1.25;
  static const leadingNormal = 1.5;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 20.0;
  static const space6 = 24.0;
  static const space8 = 32.0;
  static const space10 = 40.0;
  static const space12 = 48.0;
  static const radiusXs = 4.0;
  static const radiusSm = 8.0;
  static const radiusMd = 12.0;
  static const radiusLg = 16.0;
  static const radiusFull = 999.0;
  static const radiusControl = 20.0;
  static const radiusCard = 12.0;
  static const radiusDialog = 28.0;
  static const radiusMenu = 4.0;
  static const radiusBadge = 8.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 4.0;
  static const controlHeightSm = 32.0;
  static const controlHeight = 40.0;
  static const controlHeightLg = 56.0;
  static const rowHeight = 56.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 256.0;
  static const contentWidth = 1200.0;
  static const switchWidth = 52.0;
  static const switchHeight = 32.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 1.0;
  static const lift = 0.0;
  static const enterDistance = 8.0;
  static const enterScale = 0.95;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const mdSysShapeCornerExtraSmall = 4.0;
  static const mdSysShapeCornerSmall = 8.0;
  static const mdSysShapeCornerMedium = 12.0;
  static const mdSysShapeCornerLarge = 16.0;
  static const mdSysShapeCornerExtraLarge = 28.0;
  static const mdSysTypescaleBodyLargeSize = 16.0;
  static const mdSysTypescaleTitleLargeSize = 22.0;
  static const mdSysTypescaleHeadlineLargeSize = 32.0;
  static const mdSysTypescaleDisplaySmallSize = 36.0;
  static const mdSysStateHoverOpacity = 0.08;
  static const mdSysStatePressedOpacity = 0.1;
  static const colorBg = Color(0xFFFEF7FF);
  static const colorSurface = Color(0xFFF7F2FA);
  static const colorSurface2 = Color(0xFFECE6F0);
  static const colorSurface3 = Color(0xFFE6E0E9);
  static const colorField = Color(0xFFFEF7FF);
  static const colorTopbar = Color(0xFFFEF7FF);
  static const colorSidebar = Color(0xFFF3EDF7);
  static const colorOverlaySurface = Color(0xFFF3EDF7);
  static const colorBorder = Color(0xFFCAC4D0);
  static const colorBorderStrong = Color(0xFF79747E);
  static const colorCardBorder = Color(0xFFCAC4D0);
  static const colorText = Color(0xFF1D1B20);
  static const colorTextMuted = Color(0xFF49454F);
  static const colorTextSubtle = Color(0xFF67636B);
  static const colorLink = Color(0xFF6750A4);
  static const colorPrimary = Color(0xFF6750A4);
  static const colorPrimaryHover = Color(0xFF5B4596);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0xFFEADDFF);
  static const colorSecondaryContainer = Color(0xFFE8DEF8);
  static const colorOnSecondaryContainer = Color(0xFF1D192B);
  static const colorSuccess = Color(0xFF386A20);
  static const colorSuccessSoft = Color(0xFFB7F397);
  static const colorWarning = Color(0xFF7D5800);
  static const colorWarningSoft = Color(0xFFFFDEA6);
  static const colorDanger = Color(0xFFB3261E);
  static const colorDangerSoft = Color(0xFFF9DEDC);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF6750A4);
  static const colorFocusSoft = Color(0x3D6750A4);
  static const colorHover = Color(0x141D1B20);
  static const colorHoverSolid = Color(0xFFF1EBF4);
  static const colorSelected = Color(0xFFE8DEF8);
  static const colorSelection = Color(0x3D6750A4);
  static const colorScrim = Color(0x52000000);
  static const colorTooltip = Color(0xFF313033);
  static const colorOnTooltip = Color(0xFFF4EFF4);
  static const colorToast = Color(0xFF313033);
  static const colorOnToast = Color(0xFFF4EFF4);
  static const colorToastAction = Color(0xFFD0BCFF);
  static const mdSysColorPrimary = Color(0xFF6750A4);
  static const mdSysColorOnPrimary = Color(0xFFFFFFFF);
  static const mdSysColorPrimaryContainer = Color(0xFFEADDFF);
  static const mdSysColorOnPrimaryContainer = Color(0xFF21005D);
  static const mdSysColorSecondary = Color(0xFF625B71);
  static const mdSysColorSecondaryContainer = Color(0xFFE8DEF8);
  static const mdSysColorOnSecondaryContainer = Color(0xFF1D192B);
  static const mdSysColorTertiary = Color(0xFF7D5260);
  static const mdSysColorSurface = Color(0xFFFEF7FF);
  static const mdSysColorSurfaceContainerLowest = Color(0xFFFFFFFF);
  static const mdSysColorSurfaceContainerLow = Color(0xFFF7F2FA);
  static const mdSysColorSurfaceContainer = Color(0xFFF3EDF7);
  static const mdSysColorSurfaceContainerHigh = Color(0xFFECE6F0);
  static const mdSysColorSurfaceContainerHighest = Color(0xFFE6E0E9);
  static const mdSysColorOnSurface = Color(0xFF1D1B20);
  static const mdSysColorOnSurfaceVariant = Color(0xFF49454F);
  static const mdSysColorOutline = Color(0xFF79747E);
  static const mdSysColorOutlineVariant = Color(0xFFCAC4D0);
  static const mdSysColorError = Color(0xFFB3261E);
  static const mdSysColorOnError = Color(0xFFFFFFFF);
  static const mdSysColorErrorContainer = Color(0xFFF9DEDC);
  static const colorStateHover = Color(0x141D1B20);
  static const colorStatePress = Color(0x1A1D1B20);
  static const colorStateOnPrimary = Color(0x14FFFFFF);
  static const colorPrimaryText = Color(0xFF6750A4);
  static const darkColorBg = Color(0xFF141218);
  static const darkColorSurface = Color(0xFF1D1B20);
  static const darkColorSurface2 = Color(0xFF2B2930);
  static const darkColorSurface3 = Color(0xFF36343B);
  static const darkColorField = Color(0xFF141218);
  static const darkColorTopbar = Color(0xFF141218);
  static const darkColorSidebar = Color(0xFF211F26);
  static const darkColorOverlaySurface = Color(0xFF211F26);
  static const darkColorBorder = Color(0xFF49454F);
  static const darkColorBorderStrong = Color(0xFF938F99);
  static const darkColorCardBorder = Color(0xFF49454F);
  static const darkColorText = Color(0xFFE6E0E9);
  static const darkColorTextMuted = Color(0xFFCAC4D0);
  static const darkColorTextSubtle = Color(0xFFA09CA5);
  static const darkColorLink = Color(0xFFD0BCFF);
  static const darkColorPrimary = Color(0xFFD0BCFF);
  static const darkColorPrimaryHover = Color(0xFFDCCBFF);
  static const darkColorOnPrimary = Color(0xFF381E72);
  static const darkColorPrimarySoft = Color(0xFF4F378B);
  static const darkColorSecondaryContainer = Color(0xFF4A4458);
  static const darkColorOnSecondaryContainer = Color(0xFFE8DEF8);
  static const darkColorSuccess = Color(0xFF9CD67D);
  static const darkColorSuccessSoft = Color(0xFF205107);
  static const darkColorWarning = Color(0xFFF9BD4F);
  static const darkColorWarningSoft = Color(0xFF5C4200);
  static const darkColorDanger = Color(0xFFF2B8B5);
  static const darkColorDangerSoft = Color(0xFF8C1D18);
  static const darkColorOnDanger = Color(0xFF601410);
  static const darkColorFocus = Color(0xFFD0BCFF);
  static const darkColorFocusSoft = Color(0x4CD0BCFF);
  static const darkColorHover = Color(0x14E6E0E9);
  static const darkColorHoverSolid = Color(0xFF25232A);
  static const darkColorSelected = Color(0xFF4A4458);
  static const darkColorSelection = Color(0x4CD0BCFF);
  static const darkColorScrim = Color(0x80000000);
  static const darkColorTooltip = Color(0xFFE6E0E9);
  static const darkColorOnTooltip = Color(0xFF313033);
  static const darkColorToast = Color(0xFFE6E0E9);
  static const darkColorOnToast = Color(0xFF313033);
  static const darkColorToastAction = Color(0xFF6750A4);
  static const darkMdSysColorPrimary = Color(0xFFD0BCFF);
  static const darkMdSysColorOnPrimary = Color(0xFF381E72);
  static const darkMdSysColorPrimaryContainer = Color(0xFF4F378B);
  static const darkMdSysColorOnPrimaryContainer = Color(0xFFEADDFF);
  static const darkMdSysColorSecondary = Color(0xFFCCC2DC);
  static const darkMdSysColorSecondaryContainer = Color(0xFF4A4458);
  static const darkMdSysColorOnSecondaryContainer = Color(0xFFE8DEF8);
  static const darkMdSysColorTertiary = Color(0xFFEFB8C8);
  static const darkMdSysColorSurface = Color(0xFF141218);
  static const darkMdSysColorSurfaceContainerLowest = Color(0xFF0F0D13);
  static const darkMdSysColorSurfaceContainerLow = Color(0xFF1D1B20);
  static const darkMdSysColorSurfaceContainer = Color(0xFF211F26);
  static const darkMdSysColorSurfaceContainerHigh = Color(0xFF2B2930);
  static const darkMdSysColorSurfaceContainerHighest = Color(0xFF36343B);
  static const darkMdSysColorOnSurface = Color(0xFFE6E0E9);
  static const darkMdSysColorOnSurfaceVariant = Color(0xFFCAC4D0);
  static const darkMdSysColorOutline = Color(0xFF938F99);
  static const darkMdSysColorOutlineVariant = Color(0xFF49454F);
  static const darkMdSysColorError = Color(0xFFF2B8B5);
  static const darkMdSysColorOnError = Color(0xFF601410);
  static const darkMdSysColorErrorContainer = Color(0xFF8C1D18);
  static const darkColorStateHover = Color(0x14E6E0E9);
  static const darkColorStatePress = Color(0x1AE6E0E9);
  static const darkColorStateOnPrimary = Color(0x14381E72);
  static const darkColorPrimaryText = Color(0xFFD0BCFF);
}

ThemeData uxTheme(Brightness brightness) {
  final dark = brightness == Brightness.dark;
  final scheme = ColorScheme(
    brightness: brightness,
    primary: dark ? UxTokens.darkColorPrimary : UxTokens.colorPrimary,
    onPrimary: dark ? UxTokens.darkColorOnPrimary : UxTokens.colorOnPrimary,
    secondary: dark ? UxTokens.darkColorPrimary : UxTokens.colorPrimary,
    onSecondary: dark ? UxTokens.darkColorOnPrimary : UxTokens.colorOnPrimary,
    error: dark ? UxTokens.darkColorDanger : UxTokens.colorDanger,
    onError: dark ? UxTokens.darkColorOnDanger : UxTokens.colorOnDanger,
    surface: dark ? UxTokens.darkColorSurface : UxTokens.colorSurface,
    onSurface: dark ? UxTokens.darkColorText : UxTokens.colorText,
  );
  return ThemeData(
    colorScheme: scheme,
    fontFamily: UxTokens.fontSans.isEmpty ? null : UxTokens.fontSans,
    fontFamilyFallback: UxTokens.fontSansFallback,
    scaffoldBackgroundColor: dark ? UxTokens.darkColorBg : UxTokens.colorBg,
    useMaterial3: true,
    cardTheme: CardThemeData(
      color: scheme.surface,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(UxTokens.radiusCard)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(UxTokens.radiusControl)),
        minimumSize: Size(64, UxTokens.controlHeight),
      ),
    ),
  );
}
