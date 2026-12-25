// Factory UI — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Inter';
  static const fontSansFallback = <String>['Segoe UI', 'Roboto'];
  static const fontDisplay = 'Inter';
  static const fontDisplayFallback = <String>['Segoe UI', 'Roboto'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 13.0;
  static const textMd = 14.0;
  static const textLg = 16.0;
  static const textXl = 20.0;
  static const text2xl = 24.0;
  static const text3xl = 32.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 600.0;
  static const leadingTight = 1.2;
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
  static const radiusSm = 6.0;
  static const radiusMd = 8.0;
  static const radiusLg = 12.0;
  static const radiusFull = 999.0;
  static const radiusControl = 8.0;
  static const radiusCard = 10.0;
  static const radiusDialog = 16.0;
  static const radiusMenu = 10.0;
  static const radiusBadge = 6.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 10.0;
  static const controlHeightSm = 28.0;
  static const controlHeight = 36.0;
  static const controlHeightLg = 40.0;
  static const rowHeight = 44.0;
  static const topbarHeight = 52.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1200.0;
  static const switchWidth = 34.0;
  static const switchHeight = 20.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 0.98;
  static const enterDistance = 6.0;
  static const enterScale = 0.98;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFF7F8FA);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFEEF1F5);
  static const colorSurface3 = Color(0xFFE3E8EF);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xD9FFFFFF);
  static const colorSidebar = Color(0xFFFFFFFF);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFE2E7EE);
  static const colorBorderStrong = Color(0xFFD0D7E2);
  static const colorCardBorder = Color(0xFFE2E7EE);
  static const colorText = Color(0xFF17202B);
  static const colorTextMuted = Color(0xFF4D5866);
  static const colorTextSubtle = Color(0xFF616975);
  static const colorLink = Color(0xFF2F5BD3);
  static const colorPrimary = Color(0xFF2F5BD3);
  static const colorPrimaryHover = Color(0xFF2549AD);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A2F5BD3);
  static const colorSecondaryContainer = Color(0xFFE8EEFC);
  static const colorOnSecondaryContainer = Color(0xFF1E3F99);
  static const colorSuccess = Color(0xFF1A733F);
  static const colorSuccessSoft = Color(0x1F1F8A4C);
  static const colorWarning = Color(0xFF925700);
  static const colorWarningSoft = Color(0x1FB26A00);
  static const colorDanger = Color(0xFFBA2C37);
  static const colorDangerSoft = Color(0x1AC62F3B);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF2F5BD3);
  static const colorFocusSoft = Color(0x382F5BD3);
  static const colorHover = Color(0x0A17202B);
  static const colorHoverSolid = Color(0xFFF3F5F8);
  static const colorSelected = Color(0x142F5BD3);
  static const colorSelection = Color(0x2E2F5BD3);
  static const colorScrim = Color(0x660F141B);
  static const colorTooltip = Color(0xFF17202B);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF17202B);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFF9DB6FF);
  static const colorPrimaryText = Color(0xFF2F5BD3);
  static const darkColorBg = Color(0xFF0F141B);
  static const darkColorSurface = Color(0xFF171E27);
  static const darkColorSurface2 = Color(0xFF1F2833);
  static const darkColorSurface3 = Color(0xFF2A3441);
  static const darkColorField = Color(0xFF121821);
  static const darkColorTopbar = Color(0xD90F141B);
  static const darkColorSidebar = Color(0xFF121821);
  static const darkColorOverlaySurface = Color(0xFF1C242F);
  static const darkColorBorder = Color(0x14E7ECF2);
  static const darkColorBorderStrong = Color(0x29E7ECF2);
  static const darkColorCardBorder = Color(0x14E7ECF2);
  static const darkColorText = Color(0xFFE7ECF2);
  static const darkColorTextMuted = Color(0xFFA9B4C1);
  static const darkColorTextSubtle = Color(0xFF939DA8);
  static const darkColorLink = Color(0xFF9DB6FF);
  static const darkColorPrimary = Color(0xFF7D9CFF);
  static const darkColorPrimaryHover = Color(0xFF9DB4FF);
  static const darkColorOnPrimary = Color(0xFF0F141B);
  static const darkColorPrimarySoft = Color(0x297D9CFF);
  static const darkColorSecondaryContainer = Color(0xFF1C2A4D);
  static const darkColorOnSecondaryContainer = Color(0xFFC2D2FF);
  static const darkColorSuccess = Color(0xFF4CC483);
  static const darkColorSuccessSoft = Color(0x244CC483);
  static const darkColorWarning = Color(0xFFF0A83A);
  static const darkColorWarningSoft = Color(0x24F0A83A);
  static const darkColorDanger = Color(0xFFFF6E79);
  static const darkColorDangerSoft = Color(0x24FF6B76);
  static const darkColorOnDanger = Color(0xFF0F141B);
  static const darkColorFocus = Color(0xFF9DB4FF);
  static const darkColorFocusSoft = Color(0x597D9CFF);
  static const darkColorHover = Color(0x0DE7ECF2);
  static const darkColorHoverSolid = Color(0xFF1C242F);
  static const darkColorSelected = Color(0x247D9CFF);
  static const darkColorSelection = Color(0x4C7D9CFF);
  static const darkColorScrim = Color(0x8C000000);
  static const darkColorTooltip = Color(0xFFE7ECF2);
  static const darkColorOnTooltip = Color(0xFF0F141B);
  static const darkColorToast = Color(0xFF2A3441);
  static const darkColorOnToast = Color(0xFFE7ECF2);
  static const darkColorToastAction = Color(0xFF9DB6FF);
  static const darkColorPrimaryText = Color(0xFF82A0FF);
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
