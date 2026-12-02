using NUnit.Framework;
using UnityEngine;

namespace Neurotlon.Games.Football.Tests
{
    // Модель манекена из примитивов: видимые размеры должны совпадать с тем, обо что бьётся мяч в правилах.
    public class FootballKeeperTests
    {
        FootballTuning tuning;
        FootballKeeper keeper;

        [SetUp]
        public void SetUp()
        {
            tuning = new FootballTuning();
            var template = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            keeper = FootballKeeper.Build(tuning, KeeperMaterials.CopiesOf(template));
        }

        [TearDown]
        public void TearDown()
        {
            Object.DestroyImmediate(keeper.gameObject);
        }

        Bounds FigureBounds()
        {
            var renderers = keeper.Figure.GetComponentsInChildren<Renderer>();
            var bounds = renderers[0].bounds;
            foreach (var r in renderers) bounds.Encapsulate(r.bounds);
            return bounds;
        }

        [Test]
        public void TheFigureIsAsWideAsTheRulesSay()
        {
            var bounds = FigureBounds();
            Assert.AreEqual(tuning.EffectiveKeeperWidth, bounds.size.z, 0.04f);          // поперёк ворот это ось Z мира
            Assert.AreEqual(tuning.KeeperHeight, bounds.max.y, 0.05f);
            Assert.Less(bounds.max.x, FootballLayout.GoalMouth.x, "перед линией ворот");
            Assert.IsEmpty(keeper.GetComponentsInChildren<Collider>());
        }

        [Test]
        public void AnOffsetToTheRightMovesTheFigureToThePlayersRight()
        {
            float before = FigureBounds().center.z;
            keeper.SetOffset(0.5f);
            Assert.AreEqual(before - 0.5f, FigureBounds().center.z, 1e-3f);              // игрок смотрит в +X, справа −Z
        }
    }
}
