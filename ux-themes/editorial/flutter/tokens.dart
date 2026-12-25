// Editorial — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Inter';
  static const fontSansFallback = <String>['Segoe UI'];
  static const fontDisplay = 'Instrument Sans';
  static const fontDisplayFallback = <String>['Inter'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const fontSerif = 'Source Serif 4';
  static const fontSerifFallback = <String>['Iowan Old Style', 'Georgia'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 15.0;
  static const textLg = 18.0;
  static const textXl = 24.0;
  static const text2xl = 32.0;
  static const text3xl = 48.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 500.0;
  static const weightDisplay = 400.0;
  static const leadingTight = 1.08;
  static const leadingNormal = 1.6;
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
  static const radiusSm = 6.0;
  static const radiusMd = 8.0;
  static const radiusLg = 12.0;
  static const radiusFull = 999.0;
  static const radiusControl = 8.0;
  static const radiusCard = 12.0;
  static const radiusDialog = 16.0;
  static const radiusMenu = 10.0;
  static const radiusBadge = 999.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 10.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 38.0;
  static const controlHeightLg = 46.0;
  static const rowHeight = 52.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1120.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 0.98;
  static const enterDistance = 12.0;
  static const enterScale = 1.0;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFFFF);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF6F8FC);
  static const colorSurface3 = Color(0xFFEBF0F7);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xC7FFFFFF);
  static const colorSidebar = Color(0xFFF8FAFD);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFE3E9F2);
  static const colorBorderStrong = Color(0xFFCDD6E3);
  static const colorCardBorder = Color(0xFFE8EDF5);
  static const colorText = Color(0xFF0D253D);
  static const colorTextMuted = Color(0xFF425466);
  static const colorTextSubtle = Color(0xFF5F6E83);
  static const colorLink = Color(0xFF4F3CF0);
  static const colorPrimary = Color(0xFF4F3CF0);
  static const colorPrimaryHover = Color(0xFF3F2DD6);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A4F3CF0);
  static const colorSecondaryContainer = Color(0xFFEEF0FF);
  static const colorOnSecondaryContainer = Color(0xFF2F21A3);
  static const colorSuccess = Color(0xFF0A7752);
  static const colorSuccessSoft = Color(0x1F0E9F6E);
  static const colorWarning = Color(0xFF965A00);
  static const colorWarningSoft = Color(0x1FB76E00);
  static const colorDanger = Color(0xFFCB193B);
  static const colorDangerSoft = Color(0x1ADF1B41);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF4F3CF0);
  static const colorFocusSoft = Color(0x334F3CF0);
  static const colorHover = Color(0x0A0D253D);
  static const colorHoverSolid = Color(0xFFF6F8FC);
  static const colorSelected = Color(0x144F3CF0);
  static const colorSelection = Color(0x2E4F3CF0);
  static const colorScrim = Color(0x590D253D);
  static const colorTooltip = Color(0xFF0D253D);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF0D253D);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFB4AAFF);
  static const colorGlow = Color(0x1F00D4FF);
  static const colorPrimaryText = Color(0xFF4F3CF0);
  static const darkColorBg = Color(0xFF0B1220);
  static const darkColorSurface = Color(0xFF111A2E);
  static const darkColorSurface2 = Color(0xFF16213A);
  static const darkColorSurface3 = Color(0xFF1D2A47);
  static const darkColorField = Color(0xFF0E172A);
  static const darkColorTopbar = Color(0xCC0B1220);
  static const darkColorSidebar = Color(0xFF0D1526);
  static const darkColorOverlaySurface = Color(0xFF131D33);
  static const darkColorBorder = Color(0x14E6EDF7);
  static const darkColorBorderStrong = Color(0x29E6EDF7);
  static const darkColorCardBorder = Color(0x14E6EDF7);
  static const darkColorText = Color(0xFFE6EDF7);
  static const darkColorTextMuted = Color(0xFF9AA8BC);
  static const darkColorTextSubtle = Color(0xFF8592A6);
  static const darkColorLink = Color(0xFFA39AFF);
  static const darkColorPrimary = Color(0xFF7B6CFF);
  static const darkColorPrimaryHover = Color(0xFF8E81FF);
  static const darkColorOnPrimary = Color(0xFF0B1220);
  static const darkColorPrimarySoft = Color(0x297B6CFF);
  static const darkColorSecondaryContainer = Color(0xFF1E1F4A);
  static const darkColorOnSecondaryContainer = Color(0xFFC8C1FF);
  static const darkColorSuccess = Color(0xFF34D399);
  static const darkColorSuccessSoft = Color(0x2434D399);
  static const darkColorWarning = Color(0xFFFBBF24);
  static const darkColorWarningSoft = Color(0x24FBBF24);
  static const darkColorDanger = Color(0xFFFF5C7A);
  static const darkColorDangerSoft = Color(0x24FF5C7A);
  static const darkColorOnDanger = Color(0xFF0B1220);
  static const darkColorFocus = Color(0xFF8E81FF);
  static const darkColorFocusSoft = Color(0x597B6CFF);
  static const darkColorHover = Color(0x0DE6EDF7);
  static const darkColorHoverSolid = Color(0xFF16213A);
  static const darkColorSelected = Color(0x247B6CFF);
  static const darkColorSelection = Color(0x4C7B6CFF);
  static const darkColorScrim = Color(0x99020610);
  static const darkColorTooltip = Color(0xFFE6EDF7);
  static const darkColorOnTooltip = Color(0xFF0B1220);
  static const darkColorToast = Color(0xFF1D2A47);
  static const darkColorOnToast = Color(0xFFE6EDF7);
  static const darkColorToastAction = Color(0xFFB4AAFF);
  static const darkColorGlow = Color(0x1400D4FF);
  static const darkColorPrimaryText = Color(0xFF9488FF);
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
