// Serene — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Figtree';
  static const fontSansFallback = <String>['Segoe UI'];
  static const fontDisplay = 'Figtree';
  static const fontDisplayFallback = <String>[];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 24.0;
  static const gaugeValue = 50.0;
  static const textXs = 13.0;
  static const textSm = 14.0;
  static const textMd = 16.0;
  static const textLg = 18.0;
  static const textXl = 22.0;
  static const text2xl = 28.0;
  static const text3xl = 40.0;
  static const weightRegular = 400.0;
  static const weightMedium = 500.0;
  static const weightHeading = 600.0;
  static const weightDisplay = 700.0;
  static const leadingTight = 1.2;
  static const leadingNormal = 1.6;
  static const space1 = 4.0;
  static const space2 = 8.0;
  static const space3 = 12.0;
  static const space4 = 16.0;
  static const space5 = 24.0;
  static const space6 = 28.0;
  static const space8 = 36.0;
  static const space10 = 48.0;
  static const space12 = 64.0;
  static const radiusXs = 8.0;
  static const radiusSm = 12.0;
  static const radiusMd = 16.0;
  static const radiusLg = 24.0;
  static const radiusFull = 999.0;
  static const radiusControl = 999.0;
  static const radiusCard = 20.0;
  static const radiusDialog = 28.0;
  static const radiusMenu = 16.0;
  static const radiusBadge = 999.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 20.0;
  static const controlHeightSm = 36.0;
  static const controlHeight = 44.0;
  static const controlHeightLg = 52.0;
  static const rowHeight = 56.0;
  static const topbarHeight = 64.0;
  static const sidebarWidth = 248.0;
  static const contentWidth = 1120.0;
  static const switchWidth = 44.0;
  static const switchHeight = 26.0;
  static const focusWidth = 3.0;
  static const focusOffset = 3.0;
  static const pressScale = 0.97;
  static const enterDistance = 12.0;
  static const enterScale = 0.98;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFF7F6FB);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFF0EEF8);
  static const colorSurface3 = Color(0xFFE5E2F2);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xDBF7F6FB);
  static const colorSidebar = Color(0xFFF3F1FA);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFE6E3F0);
  static const colorBorderStrong = Color(0xFFCFCAE2);
  static const colorCardBorder = Color(0x00000000);
  static const colorText = Color(0xFF23203A);
  static const colorTextMuted = Color(0xFF4C4865);
  static const colorTextSubtle = Color(0xFF625E7A);
  static const colorLink = Color(0xFF4A4AC4);
  static const colorPrimary = Color(0xFF5656D0);
  static const colorPrimaryHover = Color(0xFF4848BE);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1A5656D0);
  static const colorSecondaryContainer = Color(0xFFDDF3EE);
  static const colorOnSecondaryContainer = Color(0xFF14564C);
  static const colorSuccess = Color(0xFF22704F);
  static const colorSuccessSoft = Color(0x1A22704F);
  static const colorWarning = Color(0xFF845200);
  static const colorWarningSoft = Color(0x1A845200);
  static const colorDanger = Color(0xFFB42318);
  static const colorDangerSoft = Color(0x14B42318);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFF5656D0);
  static const colorFocusSoft = Color(0x405656D0);
  static const colorHover = Color(0x0A23203A);
  static const colorHoverSolid = Color(0xFFF9F8FD);
  static const colorSelected = Color(0x145656D0);
  static const colorSelection = Color(0x335656D0);
  static const colorScrim = Color(0x4C23203A);
  static const colorTooltip = Color(0xFF2D2A47);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF2D2A47);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFB9BAFF);
  static const colorPrimaryText = Color(0xFF5454CC);
  static const darkColorBg = Color(0xFF14131E);
  static const darkColorSurface = Color(0xFF1C1B2A);
  static const darkColorSurface2 = Color(0xFF242236);
  static const darkColorSurface3 = Color(0xFF2E2C44);
  static const darkColorField = Color(0xFF1A1928);
  static const darkColorTopbar = Color(0xDB14131E);
  static const darkColorSidebar = Color(0xFF181725);
  static const darkColorOverlaySurface = Color(0xFF242236);
  static const darkColorBorder = Color(0xFF2E2C44);
  static const darkColorBorderStrong = Color(0xFF454262);
  static const darkColorCardBorder = Color(0x00000000);
  static const darkColorText = Color(0xFFEEEDF8);
  static const darkColorTextMuted = Color(0xFFC3C0DA);
  static const darkColorTextSubtle = Color(0xFFA6A2C0);
  static const darkColorLink = Color(0xFFAEB0FF);
  static const darkColorPrimary = Color(0xFFA3A5FA);
  static const darkColorPrimaryHover = Color(0xFFB9BAFF);
  static const darkColorOnPrimary = Color(0xFF14131E);
  static const darkColorPrimarySoft = Color(0x29A3A5FA);
  static const darkColorSecondaryContainer = Color(0xFF173A35);
  static const darkColorOnSecondaryContainer = Color(0xFFA8E6DA);
  static const darkColorSuccess = Color(0xFF6CD3A3);
  static const darkColorSuccessSoft = Color(0x246CD3A3);
  static const darkColorWarning = Color(0xFFF0C064);
  static const darkColorWarningSoft = Color(0x24F0C064);
  static const darkColorDanger = Color(0xFFFF8F86);
  static const darkColorDangerSoft = Color(0x24FF8F86);
  static const darkColorOnDanger = Color(0xFF14131E);
  static const darkColorFocus = Color(0xFFAEB0FF);
  static const darkColorFocusSoft = Color(0x59A3A5FA);
  static const darkColorHover = Color(0x0DEEEDF8);
  static const darkColorHoverSolid = Color(0xFF242236);
  static const darkColorSelected = Color(0x24A3A5FA);
  static const darkColorSelection = Color(0x4CA3A5FA);
  static const darkColorScrim = Color(0x9905040C);
  static const darkColorTooltip = Color(0xFFEEEDF8);
  static const darkColorOnTooltip = Color(0xFF14131E);
  static const darkColorToast = Color(0xFF2E2C44);
  static const darkColorOnToast = Color(0xFFEEEDF8);
  static const darkColorToastAction = Color(0xFFAEB0FF);
  static const darkColorPrimaryText = Color(0xFFA3A5FA);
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
