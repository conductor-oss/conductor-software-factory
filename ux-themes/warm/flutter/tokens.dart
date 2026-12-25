// Warm — UX theme tokens for Flutter, built by scripts/build_ux_themes.py from theme.json.
// The same values as web/tokens.css. Widgets use these constants and the theme below, never a raw Color
// or a Material palette colour.
import 'package:material_ui/material_ui.dart';

class UxTokens {
  static const fontSans = 'Nunito';
  static const fontSansFallback = <String>['Quicksand', 'SF Pro Rounded'];
  static const fontDisplay = 'Nunito';
  static const fontDisplayFallback = <String>['SF Pro Rounded'];
  static const fontMono = 'JetBrains Mono';
  static const fontMonoFallback = <String>['SFMono-Regular', 'Menlo'];
  static const wideWidth = 1240.0;
  static const proseWidth = 680.0;
  static const radiusMedia = 16.0;
  static const gaugeValue = 50.0;
  static const textXs = 12.0;
  static const textSm = 14.0;
  static const textMd = 16.0;
  static const textLg = 18.0;
  static const textXl = 22.0;
  static const text2xl = 28.0;
  static const text3xl = 40.0;
  static const weightRegular = 400.0;
  static const weightMedium = 600.0;
  static const weightHeading = 700.0;
  static const weightDisplay = 800.0;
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
  static const radiusSm = 10.0;
  static const radiusMd = 14.0;
  static const radiusLg = 20.0;
  static const radiusFull = 999.0;
  static const radiusControl = 14.0;
  static const radiusCard = 20.0;
  static const radiusDialog = 24.0;
  static const radiusMenu = 16.0;
  static const radiusBadge = 999.0;
  static const radiusAvatar = 999.0;
  static const radiusToast = 16.0;
  static const controlHeightSm = 34.0;
  static const controlHeight = 44.0;
  static const controlHeightLg = 52.0;
  static const rowHeight = 52.0;
  static const topbarHeight = 60.0;
  static const sidebarWidth = 232.0;
  static const contentWidth = 1200.0;
  static const switchWidth = 48.0;
  static const switchHeight = 28.0;
  static const focusWidth = 2.0;
  static const focusOffset = 2.0;
  static const pressScale = 0.96;
  static const enterDistance = 10.0;
  static const enterScale = 0.92;
  static const zSticky = 50.0;
  static const zOverlay = 900.0;
  static const zModal = 1000.0;
  static const colorBg = Color(0xFFFFFBF5);
  static const colorSurface = Color(0xFFFFFFFF);
  static const colorSurface2 = Color(0xFFFBF3E8);
  static const colorSurface3 = Color(0xFFF4E8D8);
  static const colorField = Color(0xFFFFFFFF);
  static const colorTopbar = Color(0xE0FFFBF5);
  static const colorSidebar = Color(0xFFFFF6EA);
  static const colorOverlaySurface = Color(0xFFFFFFFF);
  static const colorBorder = Color(0xFFEEE4D6);
  static const colorBorderStrong = Color(0xFFE0D2BF);
  static const colorCardBorder = Color(0xFFF1E7DA);
  static const colorText = Color(0xFF2D2A26);
  static const colorTextMuted = Color(0xFF5D574F);
  static const colorTextSubtle = Color(0xFF6F6860);
  static const colorLink = Color(0xFFC1381D);
  static const colorPrimary = Color(0xFFDA350F);
  static const colorPrimaryHover = Color(0xFFBD2E0D);
  static const colorOnPrimary = Color(0xFFFFFFFF);
  static const colorPrimarySoft = Color(0x1FF0603F);
  static const colorSecondaryContainer = Color(0xFFFFF1C2);
  static const colorOnSecondaryContainer = Color(0xFF6B4E00);
  static const colorSuccess = Color(0xFF1A7444);
  static const colorSuccessSoft = Color(0x2422995A);
  static const colorWarning = Color(0xFF8B5C00);
  static const colorWarningSoft = Color(0x24C98600);
  static const colorDanger = Color(0xFFB83232);
  static const colorDangerSoft = Color(0x1FD93B3B);
  static const colorOnDanger = Color(0xFFFFFFFF);
  static const colorFocus = Color(0xFFEE5F3E);
  static const colorFocusSoft = Color(0x40F0603F);
  static const colorHover = Color(0x0A2D2A26);
  static const colorHoverSolid = Color(0xFFFFF8EE);
  static const colorSelected = Color(0x1AF0603F);
  static const colorSelection = Color(0x33F0603F);
  static const colorScrim = Color(0x592D2A26);
  static const colorTooltip = Color(0xFF2D2A26);
  static const colorOnTooltip = Color(0xFFFFFFFF);
  static const colorToast = Color(0xFF2D2A26);
  static const colorOnToast = Color(0xFFFFFFFF);
  static const colorToastAction = Color(0xFFFFB59F);
  static const colorPrimaryText = Color(0xFFC22F0D);
  static const darkColorBg = Color(0xFF1A1714);
  static const darkColorSurface = Color(0xFF24201C);
  static const darkColorSurface2 = Color(0xFF2D2823);
  static const darkColorSurface3 = Color(0xFF38312B);
  static const darkColorField = Color(0xFF211D19);
  static const darkColorTopbar = Color(0xE01A1714);
  static const darkColorSidebar = Color(0xFF1E1A17);
  static const darkColorOverlaySurface = Color(0xFF2A2520);
  static const darkColorBorder = Color(0x14F5EFE6);
  static const darkColorBorderStrong = Color(0x29F5EFE6);
  static const darkColorCardBorder = Color(0x14F5EFE6);
  static const darkColorText = Color(0xFFF5EFE6);
  static const darkColorTextMuted = Color(0xFFC2B8AA);
  static const darkColorTextSubtle = Color(0xFFA1998F);
  static const darkColorLink = Color(0xFFFF8A6E);
  static const darkColorPrimary = Color(0xFFFF7A59);
  static const darkColorPrimaryHover = Color(0xFFFF8E72);
  static const darkColorOnPrimary = Color(0xFF1A1714);
  static const darkColorPrimarySoft = Color(0x29FF7A59);
  static const darkColorSecondaryContainer = Color(0xFF3D3218);
  static const darkColorOnSecondaryContainer = Color(0xFFFFD873);
  static const darkColorSuccess = Color(0xFF4CCB7E);
  static const darkColorSuccessSoft = Color(0x294CCB7E);
  static const darkColorWarning = Color(0xFFF2B630);
  static const darkColorWarningSoft = Color(0x29F2B630);
  static const darkColorDanger = Color(0xFFFF7A7A);
  static const darkColorDangerSoft = Color(0x29FF6B6B);
  static const darkColorOnDanger = Color(0xFF1A1714);
  static const darkColorFocus = Color(0xFFFF8E72);
  static const darkColorFocusSoft = Color(0x59FF7A59);
  static const darkColorHover = Color(0x0DF5EFE6);
  static const darkColorHoverSolid = Color(0xFF2D2823);
  static const darkColorSelected = Color(0x24FF7A59);
  static const darkColorSelection = Color(0x4CFF7A59);
  static const darkColorScrim = Color(0x8C000000);
  static const darkColorTooltip = Color(0xFFF5EFE6);
  static const darkColorOnTooltip = Color(0xFF1A1714);
  static const darkColorToast = Color(0xFF38312B);
  static const darkColorOnToast = Color(0xFFF5EFE6);
  static const darkColorToastAction = Color(0xFFFFB59F);
  static const darkColorPrimaryText = Color(0xFFFF7F60);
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
