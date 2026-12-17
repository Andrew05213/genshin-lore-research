using System;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace Lore
{
    partial class Wizard
    {
        const int StepHeight = 40;
        const int Quick = 150, Standard = 320, Slow = 560;
        bool MotionEnabled => window.IsLoaded && SystemParameters.ClientAreaAnimation && !SystemParameters.HighContrast;
        string currentPage;
        int currentStep = -1;
        bool samePage;
        readonly TranslateTransform marker = new TranslateTransform();
        readonly RotateTransform dial = new RotateTransform(0, 129, 152);

        // Base values always describe the final state. Interrupting a transition never
        // delays navigation or changes an element's layout or keyboard behavior.
        static DoubleAnimation Tween(double from, double to, int ms, int delay = 0) =>
            new DoubleAnimation(from, to, TimeSpan.FromMilliseconds(ms))
            {
                BeginTime = TimeSpan.FromMilliseconds(delay),
                EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut },
                FillBehavior = FillBehavior.Stop
            };

        static void Reveal(FrameworkElement item, double x, double y, int ms)
        {
            var move = new TranslateTransform();
            item.RenderTransform = move;
            if (x != 0) move.BeginAnimation(TranslateTransform.XProperty, Tween(x, 0, ms));
            if (y != 0) move.BeginAnimation(TranslateTransform.YProperty, Tween(y, 0, ms));
            item.BeginAnimation(UIElement.OpacityProperty, Tween(.12, 1, ms));
        }

        void StartMotion()
        {
            if (!MotionEnabled) return;
            Reveal(Find<FrameworkElement>("Sun"), 0, 40, 850);
            dial.BeginAnimation(RotateTransform.AngleProperty, Tween(dial.Angle - 35, dial.Angle, 900));
            Reveal(Find<FrameworkElement>("Intro"), 0, 12, Standard);
            Reveal(scroll, 0, 22, 420);
        }

        void EnterPage(string title, bool wizard)
        {
            int target = wizard ? step : -1;
            samePage = currentPage == title && currentStep == target;
            if (samePage) return;
            bool backwards = wizard && currentStep > step;
            int previous = currentStep;
            currentStep = target;
            currentPage = title;
            var line = Find<Border>("StepMark");
            line.Visibility = wizard ? Visibility.Visible : Visibility.Collapsed;
            line.RenderTransform = marker;
            Find<Canvas>("Dial").RenderTransform = dial;
            double oldY = marker.Y, oldAngle = dial.Angle;
            double angle = wizard ? (step - 1.5) * 24 : 52;
            marker.Y = Math.Max(0, target) * StepHeight;
            dial.Angle = angle;
            if (!MotionEnabled) return;
            if (wizard && previous >= 0)
                marker.BeginAnimation(TranslateTransform.YProperty, Tween(oldY, step * StepHeight, Standard));
            dial.BeginAnimation(RotateTransform.AngleProperty, Tween(oldAngle, angle, Slow));
            Reveal(Find<FrameworkElement>("Intro"), backwards ? -16 : 16, 0, 260);
            Reveal(scroll, backwards ? -32 : 32, 0, Standard);
            Find<FrameworkElement>("Stars").BeginAnimation(UIElement.OpacityProperty, Tween(.25, 1, Slow));
        }

        void ButtonFeedback(object sender, RoutedEventArgs args)
        {
            var button = args.OriginalSource as Control;
            if (!MotionEnabled || !(button is Button || button is RadioButton)) return;
            var move = new TranslateTransform();
            button.RenderTransform = move;
            move.BeginAnimation(TranslateTransform.YProperty, Tween(2, 0, Quick));
        }

        static void SelectChoice(Button button, FrameworkElement indicator)
        {
            var fill = new SolidColorBrush(((SolidColorBrush)button.Background).Color);
            button.Background = fill;
            fill.BeginAnimation(SolidColorBrush.ColorProperty, new ColorAnimation(
                Colors.White, fill.Color, TimeSpan.FromMilliseconds(210)) { FillBehavior = FillBehavior.Stop });
            var scale = new ScaleTransform();
            indicator.RenderTransformOrigin = new Point(.5, .5);
            indicator.RenderTransform = scale;
            scale.BeginAnimation(ScaleTransform.ScaleXProperty, Tween(.38, 1, 240));
            scale.BeginAnimation(ScaleTransform.ScaleYProperty, Tween(.38, 1, 240));
        }

        void CompletionMark()
        {
            var tick = new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 14,25 L 21,32 L 35,17"),
                Stroke = Ink("#14665D"), StrokeThickness = 3.5,
                StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
                StrokeLineJoin = PenLineJoin.Round, StrokeDashArray = new DoubleCollection { 11, 11 }
            };
            var seal = Add(new Border
            {
                Child = tick, Width = 50, Height = 50, CornerRadius = new CornerRadius(25),
                Background = Ink("#DCEEE5"), HorizontalAlignment = HorizontalAlignment.Left
            }, 16);
            if (!MotionEnabled) return;
            Reveal(seal, 0, 9, Standard);
            tick.BeginAnimation(System.Windows.Shapes.Shape.StrokeDashOffsetProperty, Tween(11, 0, 480));
        }
    }
}
